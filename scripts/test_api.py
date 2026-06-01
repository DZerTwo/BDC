"""Quick test: call GLM API and print raw response"""
import os
import requests
import json

API_KEY = os.environ.get("ZHIPU_API_KEY", "")
API_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"
MODEL = "glm-5.1"

if not API_KEY:
    raise RuntimeError("请先设置环境变量 ZHIPU_API_KEY")

headers = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json",
}

payload = {
    "model": MODEL,
    "messages": [
        {"role": "system", "content": "你是一个JSON测试助手。请始终返回JSON格式。"},
        {"role": "user", "content": '请分析文档"测试文件.md"与不动产登记的相关性。返回JSON: {"relevance": "high/medium/low/none", "summary": "一句话说明"}'},
    ],
    "temperature": 0.1,
    "top_p": 0.7,
    "max_tokens": 512,
}

print(f"Testing model: {MODEL}")
print(f"API URL: {API_URL}")
print("---")

try:
    resp = requests.post(API_URL, headers=headers, json=payload, timeout=30)
    print(f"HTTP Status: {resp.status_code}")
    print(f"Response headers: {dict(resp.headers)}")
    print("---")

    data = resp.json()
    print(f"Full response keys: {list(data.keys())}")

    if "choices" in data:
        content = data["choices"][0]["message"]["content"]
        print(f"Content type: {type(content)}")
        print(f"Content length: {len(content)}")
        print(f"Content (first 500 chars):")
        print(content[:500])
        print("---")

        # Try to parse as JSON
        try:
            parsed = json.loads(content)
            print(f"Parsed OK: {parsed}")
        except json.JSONDecodeError as e:
            print(f"JSON parse failed: {e}")
            # Try to find JSON block
            start = content.find("{")
            end = content.rfind("}")
            if start != -1 and end != -1:
                print(f"Found braces at {start}..{end}")
                print(f"Substring: {content[start:end+1][:200]}")
    else:
        print(f"No 'choices' in response. Full response:")
        print(json.dumps(data, indent=2, ensure_ascii=False)[:1000])

except Exception as e:
    print(f"Error: {e}")
    import traceback
    traceback.print_exc()
