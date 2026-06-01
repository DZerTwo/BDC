"""Test classify with actual prompt and a real document TOC"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
from glm_client import call_glm
from prompts import get_classify_prompts

system_prompt, user_template = get_classify_prompts()

# Use a real TOC from one of the L1 files
test_filename = "中华人民共和国土地管理法.md"
test_toc = """# 中华人民共和国土地管理法

## 第一章 总则

## 第二章 土地的所有权和使用权

## 第三章 土地利用总体规划

## 第四章 耕地保护

## 第五章 建设用地

## 第六章 监督检查

## 第七章 法律责任

## 第八章 附则"""

user_prompt = user_template.format(
    filename=test_filename,
    toc_text=test_toc,
)

print(f"System prompt ({len(system_prompt)} chars):")
print(system_prompt[:200])
print("...")
print()
print(f"User prompt ({len(user_prompt)} chars):")
print(user_prompt[:500])
print("...")
print()
print("Calling GLM...")

try:
    result = call_glm(
        system_prompt,
        user_prompt,
        model="glm-5.1",
        max_tokens=512,
    )
    print(f"\nResult type: {type(result)}")
    print(f"Result keys: {list(result.keys()) if isinstance(result, dict) else 'N/A'}")
    print(f"Result: {json.dumps(result, ensure_ascii=False, indent=2)}")

    if "relevance" in result:
        print(f"\nrelevance = {result['relevance']}")
    else:
        print("\n*** NO 'relevance' key! ***")

except Exception as e:
    print(f"\nERROR: {e}")
    import traceback
    traceback.print_exc()
