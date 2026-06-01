"""
GLM API 客户端

封装智谱 AI (GLM) API 的调用逻辑，支持：
- 自动重试
- JSON 解析容错
- 调用频率限制
- 调用日志记录
"""
import json
import time
import logging
import requests
from typing import Optional

import config

logger = logging.getLogger(__name__)

# 调用计数
_call_count = 0
_total_input_tokens = 0
_total_output_tokens = 0


def get_call_stats() -> dict:
    """获取累计调用统计"""
    return {
        "calls": _call_count,
        "input_tokens": _total_input_tokens,
        "output_tokens": _total_output_tokens,
    }


def call_glm(
    system_prompt: str,
    user_prompt: str,
    model: Optional[str] = None,
    temperature: Optional[float] = None,
    max_tokens: Optional[int] = None,
    max_retries: int = 3,
) -> dict:
    """
    调用 GLM API 并解析 JSON 响应

    Args:
        system_prompt: 系统提示词
        user_prompt: 用户提示词（包含文本内容）
        model: 模型名称（默认使用 config.MODEL_EXTRACTION）
        temperature: 温度参数
        max_tokens: 最大输出 token 数
        max_retries: 最大重试次数

    Returns:
        解析后的 JSON 对象

    Raises:
        ValueError: JSON 解析失败
        RuntimeError: API 调用失败
    """
    global _call_count, _total_input_tokens, _total_output_tokens

    if model is None:
        model = config.MODEL_EXTRACTION
    if temperature is None:
        temperature = config.EXTRACTION_TEMPERATURE
    if max_tokens is None:
        max_tokens = config.EXTRACTION_MAX_TOKENS

    api_key = config.ZHIPU_API_KEY
    if not api_key:
        raise ValueError(
            "未设置 ZHIPU_API_KEY。请在 config.py 或环境变量中配置。"
        )

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "top_p": config.EXTRACTION_TOP_P,
        "max_tokens": max_tokens,
    }

    last_error = None
    for attempt in range(max_retries):
        try:
            # 频率限制：每次调用间隔 0.5 秒
            if _call_count > 0:
                time.sleep(0.5)

            response = requests.post(
                config.GLM_API_URL,
                headers=headers,
                json=payload,
                timeout=300,
            )
            response.raise_for_status()
            data = response.json()

            # 提取内容
            content = data["choices"][0]["message"]["content"].strip()

            # 更新统计
            _call_count += 1
            usage = data.get("usage", {})
            _total_input_tokens += usage.get("prompt_tokens", 0)
            _total_output_tokens += usage.get("completion_tokens", 0)

            # 解析 JSON
            parsed = _parse_json_response(content)

            logger.debug(
                f"GLM 调用成功: model={model}, "
                f"input={usage.get('prompt_tokens', '?')}tokens, "
                f"output={usage.get('completion_tokens', '?')}tokens"
            )

            return parsed

        except requests.exceptions.RequestException as e:
            last_error = e
            wait = 2 ** attempt
            logger.warning(
                f"API 调用失败 (attempt {attempt + 1}/{max_retries}): {e}. "
                f"等待 {wait}s 后重试..."
            )
            time.sleep(wait)

        except (json.JSONDecodeError, ValueError) as e:
            # JSON 解析失败，尝试修复
            if attempt < max_retries - 1:
                logger.warning(
                    f"JSON 解析失败 (attempt {attempt + 1}): {e}. 重试..."
                )
                time.sleep(1)
            else:
                last_error = e
                break

    raise RuntimeError(f"GLM API 调用失败（已重试 {max_retries} 次）: {last_error}")


def _strip_markdown_wrapper(content: str) -> str:
    """去除 ```json ... ``` 包裹，处理闭合 ``` 缺失的情况"""
    import re
    stripped = content.strip()

    # 完整的 ```json ... ``` 块
    m = re.match(r"^```(?:json)?\s*\n?(.*?)\n?\s*```$", stripped, re.DOTALL)
    if m:
        return m.group(1).strip()

    # 有开头 ```json 但没有闭合 ```（截断响应）
    m = re.match(r"^```(?:json)?\s*\n?(.*)", stripped, re.DOTALL)
    if m:
        return m.group(1).strip()

    return stripped


def _repair_truncated_json(content: str) -> dict:
    """
    修复被 max_tokens 截断的 JSON。

    GLM 响应形如 {"triples": [{...}, {...}, {...截断...
    策略：找到最后一个完整的 triple 对象，截断并补全括号。
    """
    import re

    # 策略1：找最后一个完整 triple 的边界 }\n    {
    # 截断点之前的完整对象都能保留
    last_boundary = -1
    for m in re.finditer(r"\}\s*,\s*\{", content):
        last_boundary = m.start()

    if last_boundary > 0:
        # content[:last_boundary+1] 包含到上一个完整对象的结尾 }
        truncated = content[:last_boundary + 1]
        # 补全数组和顶层对象
        for suffix in ["]}", "]\n}", "]\n}\n"]:
            try:
                result = json.loads(truncated + suffix)
                if isinstance(result, dict) and "triples" in result:
                    n = len(result["triples"])
                    if n > 0:
                        logger.info(f"    [恢复] 从截断JSON中恢复 {n} 条三元组")
                        return result
            except json.JSONDecodeError:
                continue

    # 策略2：找最后一个 } 并尝试补全（仅1个完整 triple 的情况）
    last_brace = content.rfind("}")
    if last_brace > 0:
        truncated = content[:last_brace + 1]
        for suffix in ["]}", "]\n}", "]\n}\n"]:
            try:
                result = json.loads(truncated + suffix)
                if isinstance(result, dict) and "triples" in result:
                    n = len(result["triples"])
                    if n > 0:
                        logger.info(f"    [恢复] 从截断JSON中恢复 {n} 条三元组 (策略2)")
                        return result
            except json.JSONDecodeError:
                continue

    raise ValueError(f"无法修复截断的 JSON ({len(content)} 字符)")


def _parse_json_response(content: str) -> dict:
    """
    从 GLM 响应内容中解析 JSON

    处理以下情况：
    1. 纯 JSON
    2. 包含在 ```json ... ``` 中的 JSON
    3. 包含在 ``` ... ``` 中的 JSON
    4. JSON 前后有额外文字
    5. JSON 被 max_tokens 截断（新增：自动恢复已完成的三元组）
    """
    # 尝试 1: 直接解析
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        pass

    # 去除 markdown 代码块包裹（支持闭合缺失）
    stripped = _strip_markdown_wrapper(content)

    # 尝试 2: 去包裹后直接解析
    if stripped != content:
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            pass

    # 尝试 3: 找到第一个 { 和最后一个 }
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(stripped[start:end + 1])
        except json.JSONDecodeError:
            # 尝试 5: 修复截断的 JSON
            try:
                return _repair_truncated_json(stripped[start:])
            except ValueError:
                pass

    # 尝试 4: 找到第一个 [ 和最后一个 ]
    start = stripped.find("[")
    end = stripped.rfind("]")
    if start != -1 and end != -1 and end > start:
        try:
            result = json.loads(stripped[start:end + 1])
            return {"triples": result} if isinstance(result, list) else result
        except json.JSONDecodeError:
            pass

    # 尝试 6: 整段内容尝试截断修复（最后手段）
    start = content.find("{")
    if start != -1:
        try:
            return _repair_truncated_json(content[start:])
        except ValueError:
            pass

    raise ValueError(f"无法从响应中解析 JSON:\n{content[:500]}...")
