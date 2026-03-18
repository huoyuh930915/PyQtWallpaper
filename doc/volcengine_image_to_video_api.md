# 火山方舟图生视频 API 使用文档

## 概述

火山方舟（Volcengine Ark）提供了强大的图生视频（Image-to-Video）能力，允许开发者通过上传图片，结合提示词生成动态视频。

## 1. API 端点

```
POST https://ark.{region}.volcengineapi.com/?Action=CreateVideoGenerationTask&Version=2024-01-01
```

**支持的 Region：**
- `cn-beijing` - 北京
- `cn-shanghai` - 上海
- `ap-singapore` - 新加坡

**完整示例：**
```
https://ark.cn-beijing.volcengineapi.com/?Action=CreateVideoGenerationTask&Version=2024-01-01
```

## 2. 认证方式

### 2.1 API Key 认证（推荐）

在火山引擎控制台创建 API Key，通过 HTTP Header 传递：

```
Authorization: Bearer {YOUR_API_KEY}
```

### 2.2 AK/SK 签名认证

使用火山引擎的 AK（Access Key）和 SK（Secret Key）进行 HMAC-SHA256 签名认证。

## 3. 请求参数

### 3.1 请求头 (Headers)

| 参数 | 类型 | 必填 | 说明 |
|------|------|------|------|
| Content-Type | string | 是 | 固定值：`application/json` |
| Authorization | string | 是 | `Bearer {API_KEY}` 或签名 |
| X-Csrf-Token | string | 否 | CSRF Token（部分场景需要） |

### 3.2 请求体 (Body)

| 参数 | 类型 | 必填 | 说明 | 示例值 |
|------|------|------|------|--------|
| model | string | 是 | 图生视频模型名称 | `seedance-1.0` |
| prompt | string | 是 | 视频描述提示词 | `一只猫在草地上奔跑` |
| image_url | string | 是 | 输入图片URL（图生视频必填） | `https://example.com/cat.jpg` |
| negative_prompt | string | 否 | 负面提示词，描述不希望在视频中出现的内容 | `模糊，低质量` |
| duration | integer | 否 | 视频时长（秒），默认 5，最大 10 | `5` |
| aspect_ratio | string | 否 | 视频宽高比 | `16:9`, `9:16`, `1:1` |
| resolution | string | 否 | 视频分辨率 | `720p`, `1080p` |
| callback_url | string | 否 | 异步回调通知地址 | `https://your-domain.com/callback` |
| seed | integer | 否 | 随机种子，用于结果复现 | `42` |

### 3.3 请求体示例

```json
{
  "model": "seedance-1.0",
  "prompt": "一只可爱的猫咪在阳光下伸懒腰，毛发随风飘动",
  "image_url": "https://your-domain.com/images/cat.jpg",
  "negative_prompt": "模糊，低质量，变形，多余肢体",
  "duration": 5,
  "aspect_ratio": "16:9",
  "resolution": "720p",
  "callback_url": "https://your-domain.com/webhook/video",
  "seed": 42
}
```

## 4. 响应格式

### 4.1 成功响应

```json
{
  "request_id": "req_xxxxxxxxxxxx",
  "code": 0,
  "message": "success",
  "data": {
    "task_id": "vid_xxxxxxxxxxxx",
    "status": "pending",
    "created_at": "2024-01-15T08:30:00Z"
  }
}
```

**响应字段说明：**

| 字段 | 类型 | 说明 |
|------|------|------|
| request_id | string | 请求唯一标识 |
| code | integer | 状态码，0 表示成功 |
| message | string | 状态信息 |
| data.task_id | string | 视频生成任务ID |
| data.status | string | 任务状态：`pending`/`processing`/`completed`/`failed` |
| data.created_at | string | 任务创建时间（ISO 8601格式） |

### 4.2 错误响应

```json
{
  "request_id": "req_xxxxxxxxxxxx",
  "code": 10001,
  "message": "参数错误：缺少必填字段 'image_url'",
  "data": null
}
```

## 5. Python 代码示例

### 5.1 基础示例 - 发起图生视频任务

```python
import requests
import json

# 配置参数
API_KEY = "your_api_key_here"
REGION = "cn-beijing"
BASE_URL = f"https://ark.{region}.volcengineapi.com"

# 请求头
headers = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json"
}

# 请求体
payload = {
    "model": "seedance-1.0",
    "prompt": "一只可爱的猫咪在阳光下伸懒腰，毛发随风飘动",
    "image_url": "https://your-domain.com/images/cat.jpg",
    "negative_prompt": "模糊，低质量，变形",
    "duration": 5,
    "aspect_ratio": "16:9",
    "resolution": "720p"
}

# 发送请求
try:
    response = requests.post(
        f"{BASE_URL}/?Action=CreateVideoGenerationTask&Version=2024-01-01",
        headers=headers,
        json=payload,
        timeout=30
    )
    response.raise_for_status()

    result = response.json()
    print(f"任务创建成功！")
    print(f"任务ID: {result['data']['task_id']}")
    print(f"任务状态: {result['data']['status']}")

except requests.exceptions.RequestException as e:
    print(f"请求失败: {e}")
```

### 5.2 完整示例 - 包含任务查询和下载

```python
import requests
import json
import time
from typing import Optional, Dict, Any

class VolcengineVideoAPI:
    """火山方舟图生视频 API 客户端"""

    def __init__(self, api_key: str, region: str = "cn-beijing"):
        self.api_key = api_key
        self.region = region
        self.base_url = f"https://ark.{region}.volcengineapi.com"
        self.headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json"
        }

    def create_video_task(
        self,
        image_url: str,
        prompt: str,
        model: str = "seedance-1.0",
        negative_prompt: str = "",
        duration: int = 5,
        aspect_ratio: str = "16:9",
        resolution: str = "720p",
        callback_url: Optional[str] = None,
        seed: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        创建图生视频任务

        Args:
            image_url: 输入图片URL
            prompt: 视频描述提示词
            model: 模型名称
            negative_prompt: 负面提示词
            duration: 视频时长（秒）
            aspect_ratio: 宽高比
            resolution: 分辨率
            callback_url: 回调URL
            seed: 随机种子

        Returns:
            API 响应结果
        """
        payload = {
            "model": model,
            "prompt": prompt,
            "image_url": image_url,
            "duration": duration,
            "aspect_ratio": aspect_ratio,
            "resolution": resolution
        }

        if negative_prompt:
            payload["negative_prompt"] = negative_prompt
        if callback_url:
            payload["callback_url"] = callback_url
        if seed is not None:
            payload["seed"] = seed

        response = requests.post(
            f"{self.base_url}/?Action=CreateVideoGenerationTask&Version=2024-01-01",
            headers=self.headers,
            json=payload,
            timeout=30
        )
        response.raise_for_status()
        return response.json()

    def get_task_status(self, task_id: str) -> Dict[str, Any]:
        """
        查询视频生成任务状态

        Args:
            task_id: 任务ID

        Returns:
            任务状态信息
        """
        payload = {"task_id": task_id}

        response = requests.post(
            f"{self.base_url}/?Action=GetVideoGenerationTask&Version=2024-01-01",
            headers=self.headers,
            json=payload,
            timeout=30
        )
        response.raise_for_status()
        return response.json()

    def wait_for_completion(
        self,
        task_id: str,
        poll_interval: int = 5,
        max_retries: int = 60
    ) -> Dict[str, Any]:
        """
        轮询等待任务完成

        Args:
            task_id: 任务ID
            poll_interval: 轮询间隔（秒）
            max_retries: 最大重试次数

        Returns:
            最终任务结果
        """
        for i in range(max_retries):
            result = self.get_task_status(task_id)
            status = result.get("data", {}).get("status")

            print(f"[{i+1}/{max_retries}] 任务状态: {status}")

            if status == "completed":
                return result
            elif status == "failed":
                raise Exception(f"任务执行失败: {result.get('message')}")

            time.sleep(poll_interval)

        raise TimeoutError("等待任务超时")

    def download_video(self, video_url: str, save_path: str):
        """
        下载生成的视频

        Args:
            video_url: 视频URL
            save_path: 本地保存路径
        """
        response = requests.get(video_url, stream=True, timeout=60)
        response.raise_for_status()

        with open(save_path, 'wb') as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)

        print(f"视频已保存到: {save_path}")


# 使用示例
if __name__ == "__main__":
    # 初始化客户端
    client = VolcengineVideoAPI(
        api_key="your_api_key_here",
        region="cn-beijing"
    )

    try:
        # 1. 创建图生视频任务
        print("正在创建图生视频任务...")
        create_result = client.create_video_task(
            image_url="https://example.com/your-image.jpg",
            prompt="画面中的人物微笑着点头，自然流畅的动作",
            negative_prompt="模糊，变形，不自然的动作",
            duration=5,
            aspect_ratio="9:16",  # 适合短视频平台
            resolution="720p"
        )

        task_id = create_result["data"]["task_id"]
        print(f"任务创建成功，任务ID: {task_id}")

        # 2. 等待任务完成
        print("\n等待视频生成完成...")
        final_result = client.wait_for_completion(task_id, poll_interval=5)

        # 3. 获取视频URL并下载
        video_url = final_result["data"].get("video_url")
        if video_url:
            print(f"\n视频生成成功！")
            print(f"视频URL: {video_url}")

            # 下载视频
            client.download_video(video_url, "output_video.mp4")

    except Exception as e:
        print(f"发生错误: {e}")
```

### 5.3 异步回调处理示例

```python
from flask import Flask, request, jsonify
import json

app = Flask(__name__)

@app.route('/webhook/video', methods=['POST'])
def handle_video_callback():
    """处理视频生成完成的回调通知"""
    data = request.get_json()

    task_id = data.get('task_id')
    status = data.get('status')
    video_url = data.get('video_url')

    print(f"收到任务回调 - Task ID: {task_id}, Status: {status}")

    if status == 'completed':
        # 视频生成成功，可以进行后续处理
        print(f"视频URL: {video_url}")
        # TODO: 保存到数据库、发送通知等

    elif status == 'failed':
        # 视频生成失败
        error_message = data.get('message', '未知错误')
        print(f"任务失败: {error_message}")
        # TODO: 错误处理、重试逻辑等

    return jsonify({"code": 0, "message": "success"})

if __name__ == '__main__':
    app.run(port=5000)
```

## 6. 错误码说明

| 错误码 | 说明 | 处理建议 |
|--------|------|----------|
| 0 | 成功 | - |
| 10001 | 参数错误 | 检查请求参数格式和必填字段 |
| 10002 | 认证失败 | 检查 API Key 是否有效 |
| 10003 | 余额不足 | 充值账户余额 |
| 10004 | 配额超限 | 等待配额重置或升级套餐 |
| 10005 | 请求频率限制 | 降低请求频率 |
| 11001 | 模型不可用 | 检查模型名称是否正确 |
| 11002 | 任务创建失败 | 稍后重试或联系客服 |
| 11003 | 图片下载失败 | 检查图片URL是否可访问 |
| 11004 | 图片格式不支持 | 使用支持的图片格式（JPG、PNG） |
| 11005 | 图片尺寸超限 | 调整图片尺寸 |

## 7. 使用限制

| 限制项 | 说明 |
|--------|------|
| 并发任务数 | 默认 3 个，可通过工单申请提升 |
| 单次视频时长 | 最长 10 秒 |
| 支持图片格式 | JPG、JPEG、PNG、WEBP |
| 图片大小限制 | 单张图片最大 10MB |
| 图片分辨率 | 建议 512x512 至 2048x2048 |
| 计费方式 | 按生成视频时长计费 |

## 8. 最佳实践

### 8.1 提示词编写建议

1. **具体描述动作**："人物微笑着点头" 比 "人物在动" 效果更好
2. **描述镜头运动**："相机缓慢推进"、"轻微晃动增加真实感"
3. **控制时间节奏**："缓慢地"、"逐渐地"
4. **避免复杂场景**：单次生成避免过多主体和复杂交互

### 8.2 图片准备建议

1. **主体清晰**：图片主体应当明确、清晰
2. **背景简洁**：过于复杂的背景可能影响生成效果
3. **合适尺寸**：建议使用 1024x1024 或更高分辨率
4. **格式选择**：PNG 格式可以保留更多细节

### 8.3 性能优化

1. **使用异步回调**：避免长时间轮询，减少服务器压力
2. **合理设置超时**：根据视频时长设置适当的轮询次数
3. **实现重试机制**：网络波动时自动重试
4. **缓存结果**：避免重复生成相同内容的视频

## 9. 相关接口

| 接口 | Action | 说明 |
|------|--------|------|
| 创建视频生成任务 | CreateVideoGenerationTask | 发起图生视频/文生视频任务 |
| 查询任务状态 | GetVideoGenerationTask | 查询指定任务的详细信息 |
| 查询任务列表 | ListVideoGenerationTasks | 批量查询任务列表 |
| 取消任务 | CancelVideoGenerationTask | 取消进行中的任务 |
| 删除任务 | DeleteVideoGenerationTask | 删除已完成的任务 |

## 10. 参考链接

- [火山方舟控制台](https://console.volcengine.com/ark)
- [API 密钥管理](https://console.volcengine.com/iam/keymanage/)
- [火山方舟官方文档](https://www.volcengine.com/docs/82379)

---

**文档版本：** 1.0
**更新日期：** 2024年
