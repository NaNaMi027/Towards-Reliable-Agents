# 模型通信层：校验地址 → 组装文字或图片请求 → 调用兼容接口 → 严格解析 JSON；密钥只用于本次请求。
import json
from urllib.parse import urlsplit
import httpx
from pydantic import BaseModel, Field, SecretStr


# 定义接口配置、超时和视觉选项；SecretStr 减少密钥在对象打印中暴露。
class ModelConfig(BaseModel):
    base_url: str = 'https://api.deepseek.com'
    model: str = 'deepseek-flash'
    api_key: SecretStr = SecretStr('')
    timeout: int = Field(default=60, ge=5, le=120)
    vision_enabled: bool = False
    vision_model: str = ''


# 统一表示连接、返回格式或核验能力错误，供上层安全回退。
class ModelError(Exception):
    pass


# 封装兼容 Chat Completions 的模型客户端。
class Client:
    # 校验 URL，构造请求端点，并识别官方 DeepSeek 地址。
    def __init__(self, config):
        self.config = config
        url = config.base_url.strip().rstrip('/')
        try:
            parts = urlsplit(url)
            _ = parts.port
        except ValueError:
            raise ModelError('API 地址格式无效。') from None
        if parts.scheme not in {'http', 'https'} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ModelError('API 地址格式无效。')
        if parts.scheme == 'http' and parts.hostname not in {'localhost', '127.0.0.1', '::1'}:
            raise ModelError('远程 API 必须使用 HTTPS。')
        self.url = url if url.endswith('/chat/completions') else url + '/chat/completions'
        self.deepseek = parts.hostname == 'api.deepseek.com'

    # 根据是否带图片选择模型，发送请求并严格解析对象格式 JSON；超时或异常统一抛出 ModelError。
    def call(self, system, payload, images=None):
        model = (self.config.vision_model or self.config.model) if images else self.config.model
        if not model.strip():
            raise ModelError('请填写模型名称。')
        headers = {'Content-Type': 'application/json'}
        key = self.config.api_key.get_secret_value()
        if key:
            headers['Authorization'] = 'Bearer ' + key
        content = json.dumps(payload, ensure_ascii=False)
        # 图片以用户消息 content 数组发送；普通文字请求仍使用字符串。
        if images:
            content = [{'type': 'text', 'text': content}]
            for item in images:
                content.extend([{'type': 'text', 'text': item['label']},
                                {'type': 'image_url', 'image_url': {'url': item['url'], 'detail': 'high'}}])
        body = {'model': model, 'temperature': 0,
                'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': content}],
                'max_tokens': 4096 if images else 2200}
        # 仅官方域名附加服务商参数，自定义兼容网关不强制接收这些字段。
        if self.deepseek:
            body.update(thinking={'type': 'disabled'}, response_format={'type': 'json_object'})
        try:
            with httpx.Client(timeout=self.config.timeout, follow_redirects=False) as client:
                response = client.post(self.url, headers=headers, json=body)
            if response.status_code != 200:
                raise ModelError(f'模型服务返回 HTTP {response.status_code}，请检查地址、密钥、额度和模型名。')
            # 即使 HTTP 成功也要校验返回结构和结束状态；截断的 JSON 不用于确认事实。
            choice = response.json()['choices'][0]
            if not isinstance(choice, dict):
                raise ValueError('choice object required')
            if choice.get('finish_reason') in {'length', 'content_filter', 'tool_calls'}:
                raise ModelError('模型输出未完整结束，不能用于核验。')
            content = choice['message']['content']
            if not isinstance(content, str) or not content.strip():
                raise ValueError('Text response required')
            content = content.strip()
            if content.startswith('```'):
                content = content.split('\n', 1)[1].rsplit('```', 1)[0]
            result = json.loads(content)
            if not isinstance(result, dict):
                raise ValueError('object required')
            return result
        except ModelError:
            raise
        except (httpx.HTTPError, KeyError, ValueError, TypeError, IndexError):
            raise ModelError('模型请求超时、连接失败或返回内容不是有效 JSON。') from None
