"""Test: capture raw GLM response for classify prompt"""
import sys, os, json, requests
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config

API_KEY = config.ZHIPU_API_KEY
API_URL = config.GLM_API_URL

system_prompt = "你是一个不动产登记领域的文档分析专家。请判断给定法律文档与不动产登记领域的相关性。"
user_prompt = """请分析以下文档与不动产登记领域的相关性。

不动产登记涉及：土地、房屋、海域、林木等不动产的权利登记。

请返回 JSON 格式的判断结果：
{
  "filename": "test.md",
  "relevance": "high/medium/low/none",
  "relevant_sections": ["相关章节列表"],
  "skip_sections": ["可跳过章节列表"],
  "estimated_relevant_ratio": 0.5,
  "summary": "一句话说明"
}

相关性判断标准：
- high: 文档核心内容就是不动产登记
- medium: 文档包含重要的不动产登记相关条款
- low: 文档有少量不动产相关条款但不是核心内容
- none: 文档与不动产登记无直接关联

---
文件: 中华人民共和国土地管理法.md
---

# 中华人民共和国土地管理法
## 第一章 总则
## 第二章 土地的所有权和使用权
## 第三章 土地利用总体规划
## 第四章 耕地保护
## 第五章 建设用地
## 第六章 监督检查
## 第七章 法律责任
## 第八章 附则"""

headers = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json",
}

payload = {
    "model": "glm-5.1",
    "messages": [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ],
    "temperature": 0.1,
    "top_p": 0.7,
    "max_tokens": 512,
}

print("Calling API...", flush=True)
resp = requests.post(API_URL, headers=headers, json=payload, timeout=60)
print(f"HTTP {resp.status_code}", flush=True)

data = resp.json()
content = data["choices"][0]["message"]["content"]

print(f"\n=== RAW CONTENT ({len(content)} chars) ===")
print(content, flush=True)
print(f"\n=== END RAW CONTENT ===")
print(f"\n=== REPR ===")
print(repr(content[:300]), flush=True)
