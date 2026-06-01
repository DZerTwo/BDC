"""Test JSON parsing with actual GLM response format"""
import os
import re
import json

# Simulate the actual response content (81 chars, wrapped in ```json ```)
content = '```json\n{\n  "relevance": "none",\n  "summary": "test summary"\n}\n```'

print(f"Content ({len(content)} chars):")
print(repr(content))
print()

# Test 1: Direct parse
try:
    result = json.loads(content)
    print(f"Test 1 (direct): OK -> {result}")
except json.JSONDecodeError as e:
    print(f"Test 1 (direct): FAILED -> {e}")

# Test 2: Regex extract ```json ... ```
json_blocks = re.findall(r"```(?:json)?\s*\n?(.*?)\n?\s*```", content, re.DOTALL)
print(f"\nTest 2 (regex): found {len(json_blocks)} blocks")
for i, block in enumerate(json_blocks):
    print(f"  Block {i}: {repr(block[:100])}")
    try:
        parsed = json.loads(block.strip())
        print(f"  Parsed OK: {parsed}")
    except json.JSONDecodeError as e:
        print(f"  Parse failed: {e}")

# Test 3: Find braces
start = content.find("{")
end = content.rfind("}")
if start != -1 and end != -1 and end > start:
    substr = content[start:end+1]
    print(f"\nTest 3 (braces): found at {start}..{end}")
    print(f"  Substring: {repr(substr[:100])}")
    try:
        parsed = json.loads(substr)
        print(f"  Parsed OK: {parsed}")
    except json.JSONDecodeError as e:
        print(f"  Parse failed: {e}")

# Now test with actual API call
print("\n" + "="*60)
print("Actual API test:")
print("="*60)

import requests
API_KEY = os.environ.get("ZHIPU_API_KEY", "")
API_URL = "https://open.bigmodel.cn/api/paas/v4/chat/completions"

if not API_KEY:
    raise RuntimeError("请先设置环境变量 ZHIPU_API_KEY")

resp = requests.post(API_URL,
    headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"},
    json={
        "model": "glm-5.1",
        "messages": [
            {"role": "system", "content": "你是一个JSON测试助手。请始终返回JSON格式。"},
            {"role": "user", "content": '返回 {"relevance": "high", "summary": "测试成功"}'},
        ],
        "temperature": 0.1, "max_tokens": 256,
    },
    timeout=30)

content = resp.json()["choices"][0]["message"]["content"]
print(f"Raw content ({len(content)} chars): {repr(content)}")
print()

# Test parsing
try:
    parsed = json.loads(content)
    print(f"Direct parse: OK -> {parsed}")
except json.JSONDecodeError:
    print("Direct parse: FAILED")
    json_blocks = re.findall(r"```(?:json)?\s*\n?(.*?)\n?\s*```", content, re.DOTALL)
    print(f"Regex blocks: {len(json_blocks)}")
    for i, block in enumerate(json_blocks):
        print(f"  Block {i}: {repr(block)}")
        stripped = block.strip()
        print(f"  Stripped: {repr(stripped)}")
        try:
            parsed = json.loads(stripped)
            print(f"  Parsed: {parsed}")
        except json.JSONDecodeError as e:
            print(f"  Parse error: {e}")
            # Check for invisible chars
            for j, ch in enumerate(stripped):
                if ord(ch) < 32 and ch not in ('\n', '\r', '\t'):
                    print(f"  Invisible char at pos {j}: ord={ord(ch)}")
