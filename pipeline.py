"""
pipeline.py — ComfyUI headless workflow runner.

Extracted and refactored from:
  tests-unit/custom/pipeline_workflow_test.py

Key differences from the original:
  - run_workflow_headless() returns list[str] of saved image paths instead of
    printing them, so callers (WorkflowWorker) can emit Qt signals per image.
  - init_comfyui_nodes() is guarded by a module-level flag; safe to call
    multiple times across thread re-uses.
  - _COMFYUI_ROOT is resolved relative to this file's location so the module
    works when imported from inside the custom_nodes/ tree.
"""

import os
import sys
import json
import uuid
import asyncio
import logging

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Bootstrap: ensure ComfyUI root is importable
# ---------------------------------------------------------------------------
# PyQtWallpaper/ is at: <root>/PyQtWallpaper/
# One parent dir up lands on the ComfyUI root.
_COMFYUI_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _pin_comfyui_root() -> None:
    """Ensure _COMFYUI_ROOT is at sys.path[0].

    Custom nodes loaded by init_comfyui_nodes() (e.g. ComfyUI Manager) can
    inject their own directories at position 0, which may contain a utils.py
    that shadows ComfyUI's utils/ package and causes
    'utils is not a package' errors.  Call this after any node-loading step.
    """
    if sys.path and sys.path[0] == _COMFYUI_ROOT:
        return
    try:
        sys.path.remove(_COMFYUI_ROOT)
    except ValueError:
        pass
    print(f"before Pinning ComfyUI root at sys.path[0]: {sys.path}")
    sys.path.insert(0, _COMFYUI_ROOT)
    print(f"after Pinning ComfyUI root at sys.path[0]: {sys.path}")


_pin_comfyui_root()

import comfy.options
comfy.options.enable_args_parsing()

import folder_paths

# Import wallpaper utilities for reading current wallpaper path
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "custom_nodes", "huoyuh-comfyui-wallpaper")))
from wallpaper_utils import com_get_wallpaper_path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_SEED_CONTROL_VALUES = {"fixed", "increment", "decrement", "randomize"}
_nodes_initialised   = False   # module-level guard


# ---------------------------------------------------------------------------
# UI-graph → API prompt converter (verbatim from pipeline_workflow_test.py)
# ---------------------------------------------------------------------------

def _is_widget_type(type_str: object) -> bool:
    """Return True if this INPUT_TYPES entry is a widget (not a link connection)."""
    if isinstance(type_str, (list, tuple)):
        return True
    return type_str in ("INT", "FLOAT", "STRING", "BOOLEAN", "IMAGEUPLOAD", "COMBO")


def _iter_input_specs(node_class):
    """
    Yield (name, type_str, config_dict) for every required + optional input
    of the node class, in the order ComfyUI populates widgets.
    """
    try:
        input_types = node_class.INPUT_TYPES()
    except Exception as exc:
        log.debug("INPUT_TYPES() failed for %s: %s", node_class, exc)
        return

    for category in ("required", "optional"):
        for name, spec in input_types.get(category, {}).items():
            if isinstance(spec, (list, tuple)) and len(spec) >= 1:
                type_str = spec[0]
                config   = spec[1] if len(spec) > 1 else {}
            else:
                type_str = spec
                config   = {}
            yield name, type_str, config


def ui_to_api(workflow: dict, node_class_mappings: dict) -> dict:
    """
    Convert a ComfyUI UI-format workflow JSON to the flat API prompt dict.
    """
    links_by_id: dict = {}
    for link in workflow.get("links", []):
        link_id, src_node_id, src_slot, _dst, _dst_slot, _type = link
        links_by_id[link_id] = (str(src_node_id), int(src_slot))

    prompt: dict = {}

    for node in workflow.get("nodes", []):
        node_id   = str(node["id"])
        node_type = node.get("type", "")

        if node.get("mode", 0) in (2, 4):
            continue

        if node_type not in node_class_mappings:
            log.warning("Unknown node type %r (id=%s) — skipped", node_type, node_id)
            continue

        node_class = node_class_mappings[node_type]

        linked_inputs: dict = {}
        # promoted_widget_inputs: inputs that were originally widgets but have been
        # wired to a link.  They still occupy a slot in widgets_values even though
        # the value is overridden by the incoming link, so widget_idx must advance
        # past them to keep subsequent widget reads aligned.
        promoted_widget_inputs: set = set()
        for inp in node.get("inputs", []):
            link_id = inp.get("link")
            if link_id is not None and link_id in links_by_id:
                linked_inputs[inp["name"]] = links_by_id[link_id]
            if "widget" in inp:
                promoted_widget_inputs.add(inp["name"])

        widget_idx     = 0
        widgets_values = node.get("widgets_values", [])
        inputs: dict   = {}

        for name, type_str, config in _iter_input_specs(node_class):
            is_forced_input = config.get("forceInput", False) or config.get("defaultInput", False)
            is_widget       = _is_widget_type(type_str) and not is_forced_input

            if name in linked_inputs:
                inputs[name] = list(linked_inputs[name])
                # If this was a promoted widget its original value still sits in
                # widgets_values at the current widget_idx — skip over it so that
                # the next real widget reads the correct slot.
                if name in promoted_widget_inputs and is_widget:
                    widget_idx += 1
            elif is_widget:
                if widget_idx < len(widgets_values):
                    value = widgets_values[widget_idx]
                    widget_idx += 1
                    inputs[name] = value
                    if (
                        type_str in ("INT", "FLOAT")
                        and ("seed" in name or "noise_seed" in name)
                        and widget_idx < len(widgets_values)
                        and widgets_values[widget_idx] in _SEED_CONTROL_VALUES
                    ):
                        widget_idx += 1

        prompt[node_id] = {"class_type": node_type, "inputs": inputs}

    return prompt


# ---------------------------------------------------------------------------
# Minimal PromptServer mock (no WebSocket / HTTP needed)
# ---------------------------------------------------------------------------

class _FakeRoutes:
    """No-op stand-in for aiohttp RouteTableDef used by custom nodes at import time."""

    def _noop_decorator(self, *args, **kwargs):
        def decorator(fn):
            return fn
        return decorator

    get    = _noop_decorator
    post   = _noop_decorator
    put    = _noop_decorator
    delete = _noop_decorator
    patch  = _noop_decorator
    static = _noop_decorator


class _FakeRouter:
    """No-op stand-in for aiohttp Application.router."""
    def add_get(self, *args, **kwargs): pass
    def add_post(self, *args, **kwargs): pass
    def add_route(self, *args, **kwargs): pass


class _FakeApp:
    """No-op stand-in for aiohttp.web.Application."""
    def __init__(self):
        self.router = _FakeRouter()
    def add_routes(self, *args, **kwargs): pass
    def add_subapp(self, *args, **kwargs): pass


class _FakeServer:
    """Duck-typed stand-in for PromptServer — no WebSocket or HTTP needed."""

    def __init__(self):
        self.client_id          = None   # None → suppress all WebSocket sends
        self.last_node_id       = None
        self.routes             = _FakeRoutes()
        self.app                = _FakeApp()
        self.on_prompt_handlers = []

    def send_sync(self, event, data, sid=None):
        pass  # no-op

    def queue_updated(self):
        pass  # no-op

    def add_on_prompt_handler(self, handler):
        self.on_prompt_handlers.append(handler)

    def trigger_on_prompt(self, json_data):
        for handler in self.on_prompt_handlers:
            try:
                json_data = handler(json_data)
            except Exception:
                pass
        return json_data

    def send_progress_text(self, *args, **kwargs):
        pass  # no-op


# ---------------------------------------------------------------------------
# One-time node initialisation
# ---------------------------------------------------------------------------

def init_comfyui_nodes() -> None:
    """
    Initialise ComfyUI built-in and custom nodes (populates NODE_CLASS_MAPPINGS).
    Safe to call multiple times — only runs once per process.
    """
    global _nodes_initialised
    if _nodes_initialised:
        return

    import nodes as _nodes
    log.info("Initialising ComfyUI nodes …")

    _pin_comfyui_root()
    # Register a fake PromptServer.instance before loading custom nodes so that
    # nodes that decorate routes at import time (e.g. comfyui-inspire-pack)
    # don't raise AttributeError: 'PromptServer' has no attribute 'instance'.
    import server as _server
    if not hasattr(_server.PromptServer, "instance") or _server.PromptServer.instance is None:
        _server.PromptServer.instance = _FakeServer()

    failures = asyncio.run(_nodes.init_extra_nodes())
    if failures:
        log.warning("%d custom node(s) failed to load: %s", len(failures), failures)
    _nodes_initialised = True
    log.info("ComfyUI nodes initialised")

    # Re-pin ComfyUI root at sys.path[0]: custom nodes may have prepended
    # their own directories during loading, which can shadow built-in packages
    # like utils/ with a competing utils.py.
    log.debug("sys.path[0] pinned to %s", _COMFYUI_ROOT)


# ---------------------------------------------------------------------------
# Memory cleanup utilities
# ---------------------------------------------------------------------------

def free_executor_memory(executor) -> None:
    """
    Free executor memory after workflow execution completes.

    This mirrors the cleanup logic in ComfyUI/main.py after prompt execution:
      1. Unload all models from VRAM
      2. Reset the executor to clear cached data
      3. Run garbage collection
      4. Clear GPU cache
    """
    import gc

    # 1. Unload all models
    try:
        import comfy.model_management as model_management
        model_management.unload_all_models()
    except Exception as e:
        log.debug("unload_all_models skipped: %s", e)

    # 2. Reset executor to clear cached data
    if executor is not None:
        try:
            executor.reset()
        except Exception as e:
            log.debug("executor.reset() skipped: %s", e)

    # 3. Force garbage collection
    gc.collect()

    # 4. Clear GPU cache
    try:
        import comfy.model_management as model_management
        model_management.soft_empty_cache()
    except Exception as e:
        log.debug("soft_empty_cache skipped: %s", e)

    log.info("Executor memory freed")


# ---------------------------------------------------------------------------
# Internal helper functions
# ---------------------------------------------------------------------------

def _load_workflow_json(workflow_path: str) -> dict:
    """
    Load workflow JSON from file.

    Parameters
    ----------
    workflow_path : Path to workflow JSON file.

    Returns
    -------
    dict : Parsed workflow dictionary.

    Raises
    ------
    FileNotFoundError if the file does not exist.
    """
    log.info("Loading workflow: %s", workflow_path)
    with open(workflow_path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _convert_workflow_to_prompt(workflow: dict, node_class_mappings: dict) -> dict:
    """
    Convert workflow to API prompt format if needed.

    Parameters
    ----------
    workflow : Workflow dict (UI or API format).
    node_class_mappings : NODE_CLASS_MAPPINGS from nodes module.

    Returns
    -------
    dict : API prompt format.

    Raises
    ------
    RuntimeError if the prompt is empty.
    """
    first_val = next(iter(workflow.values()), None) if isinstance(workflow, dict) else None
    if isinstance(first_val, dict) and "class_type" in first_val:
        log.info("Workflow already in API format")
        return workflow
    else:
        prompt = ui_to_api(workflow, node_class_mappings)
        log.info("Converted UI graph → API prompt (%d nodes)", len(prompt))
        return prompt


def _inject_wallpaper_params(
    prompt: dict,
    output_image_width: int | None,
    output_image_height: int | None,
    screen: int | None,
    current_wallpaper_path: str,
) -> None:
    """
    Inject WallpaperInputParameters overrides into the prompt (in-place).

    Parameters
    ----------
    prompt : API prompt dict to modify in-place.
    output_image_width : Optional width override.
    output_image_height : Optional height override.
    screen : Optional screen index override.
    current_wallpaper_path : Path to current wallpaper image.
    """
    for node_id, node_data in prompt.items():
        if node_data.get("class_type") == "WallpaperInputParameters":
            inputs = node_data["inputs"]

            # Inject dimension overrides
            if output_image_width is not None:
                inputs["output_image_width"] = output_image_width
            if output_image_height is not None:
                inputs["output_image_height"] = output_image_height

            # Determine which screen to use (override or existing value)
            effective_screen = screen if screen is not None else inputs.get("screen", 0)

            # Inject wallpaper path
            try:
                inputs["input_image_path"] = current_wallpaper_path
                log.info(
                    "Injected into WallpaperInputParameters (node %s): %sx%s, screen=%s, input_image_path=%s",
                    node_id,
                    inputs.get("output_image_width"),
                    inputs.get("output_image_height"),
                    effective_screen,
                    current_wallpaper_path,
                )
            except Exception as e:
                log.warning("Failed to get wallpaper path for screen %s: %s", effective_screen, e)
                inputs["input_image_path"] = ""

            # Inject screen override if provided
            if screen is not None:
                inputs["screen"] = screen


def _validate_workflow_prompt(prompt: dict) -> tuple[str, set]:
    """
    Validate the workflow prompt.

    Parameters
    ----------
    prompt : API prompt dict.

    Returns
    -------
    tuple[str, set] : (prompt_id, good_outputs)

    Raises
    ------
    RuntimeError if validation fails.
    """
    from execution import validate_prompt

    prompt_id = str(uuid.uuid4())
    valid, error, good_outputs, node_errors = asyncio.run(
        validate_prompt(prompt_id, prompt, None)
    )

    if not valid:
        raise RuntimeError(
            "Prompt validation failed:\n"
            + json.dumps(error, indent=2, default=str)
            + "\n\nNode errors:\n"
            + json.dumps(node_errors, indent=2, default=str)
        )

    log.info("Validation OK — output nodes: %s", good_outputs)
    return prompt_id, good_outputs


def _execute_workflow(prompt: dict, prompt_id: str, good_outputs: set):
    """
    Create executor and execute the workflow.

    Parameters
    ----------
    prompt : API prompt dict.
    prompt_id : Unique prompt identifier.
    good_outputs : Set of output node IDs to execute.

    Returns
    -------
    PromptExecutor : The executor after execution.

    Raises
    ------
    RuntimeError if execution fails.
    """
    from execution import PromptExecutor

    server = _FakeServer()
    executor = PromptExecutor(server, cache_args={"lru": 0, "ram": 16.0})

    log.info("Executing workflow …")
    executor.execute(prompt, prompt_id, extra_data={}, execute_outputs=good_outputs)

    if not executor.success:
        error_events = [
            (evt, data)
            for evt, data in executor.status_messages
            if "error" in evt or "interrupt" in evt
        ]
        raise RuntimeError(
            "Execution failed.\n"
            + json.dumps(error_events, indent=2, default=str)
        )

    log.info("Execution complete")
    return executor


def _collect_output_paths(executor) -> list[str]:
    """
    Collect output image/video paths from executor results.

    Parameters
    ----------
    executor : PromptExecutor after execution.

    Returns
    -------
    list[str] : List of absolute paths to output files.
    """
    outputs = executor.history_result.get("outputs", {})
    image_paths = []

    for node_id, ui_data in outputs.items():
        # ---- images ----
        for img_info in ui_data.get("images", []):
            filename = img_info.get("filename", "")
            subfolder = img_info.get("subfolder", "")
            img_type = img_info.get("type", "output")

            base_dir = (
                folder_paths.get_temp_directory()
                if img_type == "temp"
                else folder_paths.get_output_directory()
            )

            full_path = os.path.normpath(os.path.join(base_dir, subfolder, filename))
            log.info("[output] node=%s image → %s", node_id, full_path)
            image_paths.append(full_path)

        # ---- videos ----
        for vid_info in ui_data.get("videos", []):
            filename = vid_info.get("filename", "")
            subfolder = vid_info.get("subfolder", "")
            vid_type = vid_info.get("type", "output")

            base_dir = (
                folder_paths.get_temp_directory()
                if vid_type == "temp"
                else folder_paths.get_output_directory()
            )

            full_path = os.path.normpath(os.path.join(base_dir, subfolder, filename))
            log.info("[output] node=%s video → %s", node_id, full_path)
            image_paths.append(full_path)

    return image_paths


# ---------------------------------------------------------------------------
# Main headless runner
# ---------------------------------------------------------------------------

def run_workflow_headless(
    workflow_path: str,
    output_image_width: int | None = None,
    output_image_height: int | None = None,
    screen: int | None = None,
    current_wallpaper_path: str | None = None,
) -> list[str]:
    """
    Load, convert, validate and execute a ComfyUI workflow JSON.

    Parameters
    ----------
    workflow_path : Absolute or relative path to a UI-format or API-format
                    workflow JSON file.
    output_image_width : Optional override for WallpaperInputParameters nodes.
    output_image_height : Optional override for WallpaperInputParameters nodes.
    screen : Optional override for monitor index (0 = primary).
    current_wallpaper_path : Optional path to current wallpaper. If not provided,
                             will be fetched using com_get_wallpaper_path().

    Returns
    -------
    list[str] : Absolute paths of every image file produced by OUTPUT_NODE
                nodes (SaveImage, PreviewImage, ImageSaver, …).
                Empty list if the workflow produced no images.

    Raises
    ------
    RuntimeError  on validation or execution failure.
    FileNotFoundError if workflow_path does not exist.
    """
    from nodes import NODE_CLASS_MAPPINGS

    # Step 0: Get current wallpaper path
    if current_wallpaper_path is None:
        current_wallpaper_path = com_get_wallpaper_path(screen if screen is not None else 0)
    log.info(f"Using wallpaper path: {current_wallpaper_path}")

    init_comfyui_nodes()

    # Step 1: Load workflow JSON
    workflow = _load_workflow_json(workflow_path)

    # Step 2: Convert UI format to API format
    prompt = _convert_workflow_to_prompt(workflow, NODE_CLASS_MAPPINGS)
    if not prompt:
        raise RuntimeError(
            "Workflow produced an empty prompt — all nodes may be unknown or muted."
        )

    # Step 3: Inject WallpaperInputParameters overrides
    _inject_wallpaper_params(prompt, output_image_width, output_image_height, screen, current_wallpaper_path)

    # Step 4: Validate
    prompt_id, good_outputs = _validate_workflow_prompt(prompt)

    # Step 5: Execute
    executor = _execute_workflow(prompt, prompt_id, good_outputs)

    # Step 6: Collect output paths
    image_paths = _collect_output_paths(executor)

    # Step 7: Cleanup to free memory
    log.info("Cleaning up executor and server to free memory...")
    free_executor_memory(executor)
    log.info("Pipeline cleanup complete")

    return image_paths
