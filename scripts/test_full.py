"""Test: dump full API response"""
import sys, os, json, requests
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config

API_KEY = config.ZHIPU_API_KEY
API_URL = config.GLM_API_URL

headers = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json",
}

payload = {
    "model": "glm-5.1",
    "messages": [
        {"role": "system", "content": "你是一个JSON测试助手。请始终返回JSON格式。"},
        {"role": "user", "content": '分析文件"土地管理法.md"与不动产登记的相关性。返回JSON: {"relevance": "high/medium/low/none", "summary": "说明"}'},
    ],
    "temperature": 0.1,
    "top_p": 0.7,
    "max_tokens": 512,
}

print("Calling API...", flush=True)
resp = requests.post(API_URL, headers=headers, json=payload, timeout=60)
print(f"HTTP {resp.status_code}", flush=True)

# Save raw response to file for inspection
raw_text = resp.text
with open(os.path.join(os.path.dirname(__file__), "..", "output", "glm_response.json"), "w", encoding="utf-8") as f:
    f.write(raw_text)

data = resp.json()
print(f"\nFull response keys: {list(data.keys())}")
print(f"Model: {data.get('model')}")
print(f"Usage: {data.get('usage')}")

if "choices" in data:
    for i, choice in enumerate(data["choices"]):
        print(f"\nChoice {i}:")
        print(f"  finish_reason: {choice.get('finish_reason')}")
        msg = choice.get("message", {})
        print(f"  message keys: {list(msg.keys())}")
        print(f"  role: {msg.get('role')}")
        content = msg.get("content", "")
        print(f"  content ({len(content)} chars): {repr(content[:200])}")
else:
    print("\nNo choices. Full response:")
    print(json.dumps(data, indent=2, ensure_ascii=False)[:2000])

# Also try with glm-4-flash
print("\n\n=== Trying glm-4-flash ===")
payload["model"] = "glm-4-flash"
resp2 = requests.post(API_URL, headers=headers, json=payload, timeout=60)
data2 = resp2.json()
print(f"HTTP {resp2.status_code}, model: {data2.get('model')}, usage: {data2.get('usage')}")
if "choices" in data2:
    content = data2["choices"][0]["message"].get("content", "")
    print(f"Content ({len(content)} chars): {repr(content[:200])}")
