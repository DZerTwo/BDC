"""
Phase 1: 预处理与智能分块

1. 文件级相关性分类（GLM 辅助）
2. 基于章节结构的智能分块
3. 添加元数据头
"""
import os
import re
import json
import glob
import logging
from typing import Optional

import config
from glm_client import call_glm, get_call_stats
from prompts import get_classify_prompts
from clean_noise import is_known_bad, collect_all_md_files

logger = logging.getLogger(__name__)


# ============================================================
# 章节切分工具
# ============================================================

# 法律文档的章节标记模式
SECTION_PATTERNS = [
    # "第一编 物权" / "第二编 合同"
    (r"^#+\s*(第[一二三四五六七八九十百千]+编)\s+", "编"),
    # "第一章 总则" / "第二章 自然人"
    (r"^#+\s*(第[一二三四五六七八九十百千]+章)\s+", "章"),
    # "第一节 一般规定"
    (r"^#+\s*(第[一二三四五六七八九十百千]+节)\s+", "节"),
    # "## 第一条 ..." or "## 第1条"
    (r"^#+\s*(第[一二三四五六七八九十百千\d]+条)\s*", "条"),
    # "1 范围" / "4.1 总体要求" (技术标准格式)
    (r"^#+\s*(\d+(?:\.\d+)*)\s+\S", "std_section"),
    # "附录 A" / "附录A"
    (r"^#+\s*(附录\s*[A-Z])", "appendix"),
]


def split_into_sections(text: str) -> list:
    """
    按法律文档结构切分为章节列表

    Returns:
        [{"title": "第一编 物权", "level": "编",
          "start_line": 100, "content": "..."}, ...]
    """
    lines = text.split("\n")
    sections = []
    current_title = "前言/总则"
    current_level = "document"
    current_start = 0
    current_lines = []

    for i, line in enumerate(lines):
        matched = False
        for pattern, level in SECTION_PATTERNS:
            m = re.match(pattern, line.strip())
            if m:
                # 保存之前的 section
                if current_lines:
                    sections.append({
                        "title": current_title,
                        "level": current_level,
                        "start_line": current_start,
                        "end_line": i - 1,
                        "content": "\n".join(current_lines),
                    })

                current_title = m.group(1) + line.strip()[m.end(1):]
                current_level = level
                current_start = i
                current_lines = [line]
                matched = True
                break

        if not matched:
            current_lines.append(line)

    # 保存最后一个 section
    if current_lines:
        sections.append({
            "title": current_title,
            "level": current_level,
            "start_line": current_start,
            "end_line": len(lines) - 1,
            "content": "\n".join(current_lines),
        })

    return sections


def smart_chunk(
    text: str,
    filename: str,
    layer: str,
    relevant_sections: Optional[list] = None,
    max_chunk_chars: int = 15000,
) -> list:
    """
    智能分块：按法律文档结构切分，确保不在条/节中间断开

    Args:
        text: 文档全文
        filename: 文件名
        layer: 层级 (L1/L2/L3/L4)
        relevant_sections: 需要保留的章节标题关键词列表（None=全部保留）
        max_chunk_chars: 每块最大字符数

    Returns:
        [{"filename": "...", "layer": "...", "section": "...",
          "article_range": "...", "text": "..."}, ...]
    """
    sections = split_into_sections(text)

    # 过滤不相关的章节
    if relevant_sections is not None:
        filtered = []
        for sec in sections:
            keep = any(kw in sec["title"] for kw in relevant_sections)
            # 始终保留总则/前言
            if any(kw in sec["title"] for kw in ["总则", "总 则", "前言", "一般规定"]):
                keep = True
            if keep:
                filtered.append(sec)
        sections = filtered

    # 合并小章节为大块
    chunks = []
    current_chunk_sections = []
    current_chars = 0

    for sec in sections:
        sec_chars = len(sec["content"])

        # 如果单个 section 就超过 max_chunk_chars，尝试二次切分
        if sec_chars >= max_chunk_chars:
            # 先保存之前积累的
            if current_chunk_sections:
                chunks.append(_build_chunk(current_chunk_sections, filename, layer))
                current_chunk_sections = []
                current_chars = 0
            # 二次切分：按 "第X条" 边界或固定长度
            sub_chunks = _split_large_section(sec, max_chunk_chars)
            for sub in sub_chunks:
                chunks.append(_build_chunk([sub], filename, layer))
            continue

        # 累加判断是否需要切分
        if current_chars + sec_chars > max_chunk_chars and current_chunk_sections:
            chunks.append(_build_chunk(current_chunk_sections, filename, layer))
            current_chunk_sections = []
            current_chars = 0

        current_chunk_sections.append(sec)
        current_chars += sec_chars

    # 最后一块
    if current_chunk_sections:
        chunks.append(_build_chunk(current_chunk_sections, filename, layer))

    return chunks


def _split_large_section(sec: dict, max_chars: int) -> list:
    """
    对超长章节进行二次切分

    优先按 "第X条" 边界切分，如无条款标记则按固定长度切分。
    """
    text = sec["content"]
    lines = text.split("\n")

    # 尝试按 "第X条" 行切分
    article_starts = []
    for i, line in enumerate(lines):
        if re.match(r"^#+\s*第[一二三四五六七八九十百千\d]+条", line.strip()):
            article_starts.append(i)

    if len(article_starts) >= 2:
        # 按条款边界切分
        sub_sections = []
        for j in range(len(article_starts)):
            start = article_starts[j]
            end = article_starts[j + 1] if j + 1 < len(article_starts) else len(lines)
            sub_text = "\n".join(lines[start:end])

            if len(sub_text) <= max_chars:
                # 累积到当前子块
                if sub_sections and len(sub_sections[-1]["content"]) + len(sub_text) <= max_chars:
                    sub_sections[-1]["content"] += "\n" + sub_text
                    sub_sections[-1]["end_line"] = end - 1
                else:
                    sub_sections.append({
                        "title": sec["title"] + f" (部分{j + 1})",
                        "level": sec["level"],
                        "start_line": start,
                        "end_line": end - 1,
                        "content": sub_text,
                    })
            else:
                sub_sections.append({
                    "title": sec["title"] + f" (部分{j + 1})",
                    "level": sec["level"],
                    "start_line": start,
                    "end_line": end - 1,
                    "content": sub_text,
                })

        return sub_sections

    # 无条款标记，按固定长度切分
    sub_sections = []
    chunk_start = 0
    part = 1
    while chunk_start < len(lines):
        chunk_end = chunk_start
        chars = 0
        while chunk_end < len(lines) and chars < max_chars:
            chars += len(lines[chunk_end]) + 1
            chunk_end += 1

        sub_text = "\n".join(lines[chunk_start:chunk_end])
        sub_sections.append({
            "title": sec["title"] + f" (部分{part})",
            "level": sec["level"],
            "start_line": chunk_start,
            "end_line": chunk_end - 1,
            "content": sub_text,
        })
        chunk_start = chunk_end
        part += 1

    return sub_sections


def _build_chunk(sections: list, filename: str, layer: str) -> dict:
    """将多个 section 合并为一个 chunk"""
    text_parts = []
    titles = []
    first_article = None
    last_article = None

    for sec in sections:
        text_parts.append(sec["content"])
        titles.append(sec["title"])

        # 提取条款范围
        articles = re.findall(r"第([一二三四五六七八九十百千\d]+)条", sec["content"])
        if articles:
            if first_article is None:
                first_article = articles[0]
            last_article = articles[-1]

    # 构建条款范围描述
    article_range = ""
    if first_article and last_article:
        if first_article == last_article:
            article_range = f"第{first_article}条"
        else:
            article_range = f"第{first_article}条至第{last_article}条"

    # 构建 section 描述
    section_desc = " / ".join(titles[:3])
    if len(titles) > 3:
        section_desc += f" 等{len(titles)}个章节"

    full_text = "\n\n".join(text_parts)

    # 添加元数据头
    metadata_header = (
        f"[文件: {filename}]\n"
        f"[层级: {layer}]\n"
        f"[章节: {section_desc}]\n"
    )
    if article_range:
        metadata_header += f"[条款范围: {article_range}]\n"
    metadata_header += "---\n"

    return {
        "filename": filename,
        "layer": layer,
        "section": section_desc,
        "article_range": article_range,
        "text": metadata_header + full_text,
        "raw_text": full_text,
        "char_count": len(full_text),
    }


# ============================================================
# 相关性分类
# ============================================================

def classify_file(filepath: str, layer: str) -> dict:
    """
    调用 GLM 判断文件相关性

    Returns:
        {"filename": "...", "relevance": "high/medium/low/none",
         "relevant_sections": [...], "skip_sections": [...], ...}
    """
    filename = os.path.basename(filepath)

    # 检查 L1 手动过滤规则
    for rule_key, rule in config.L1_FILTER_RULES.items():
        if rule_key in filename:
            if rule.get("skip_all"):
                return {
                    "filename": filename,
                    "relevance": "none",
                    "relevant_sections": [],
                    "skip_sections": ["全部"],
                    "estimated_relevant_ratio": 0.0,
                    "summary": rule["skip_desc"],
                    "source": "manual_rule",
                }
            else:
                return {
                    "filename": filename,
                    "relevance": "medium",
                    "relevant_sections": rule["keep_keywords"],
                    "skip_sections": [rule.get("skip_desc", "")],
                    "estimated_relevant_ratio": 0.3,
                    "summary": rule.get("keep_sections_desc", ""),
                    "source": "manual_rule",
                }

    # 读取文件的前 2000 字符 + 目录
    with open(filepath, "r", encoding="utf-8") as f:
        content = f.read()

    # 提取目录/标题结构
    toc_lines = []
    for line in content.split("\n")[:100]:
        if re.match(r"^#+\s", line.strip()):
            toc_lines.append(line.strip())
    toc_text = "\n".join(toc_lines[:50]) if toc_lines else content[:2000]

    system_prompt, user_template = get_classify_prompts()
    user_prompt = user_template.format(
        filename=filename,
        toc_text=toc_text,
    )

    result = call_glm(
        system_prompt,
        user_prompt,
        model=config.MODEL_CLASSIFY,  # 用轻量模型降低成本
        max_tokens=512,
    )
    result["filename"] = filename
    result["source"] = "glm_classify"

    # 容错：确保 relevance 字段存在
    if "relevance" not in result:
        # 尝试从其他常见字段推断
        for key in ("relevance_level", "level", "score"):
            if key in result:
                val = str(result[key]).lower()
                if val in ("high", "medium", "low", "none"):
                    result["relevance"] = val
                    break
        else:
            # 默认保守处理为 high
            result["relevance"] = "high"
            logger.warning(f"GLM 分类结果缺少 relevance 字段，默认设为 high")

    return result


# ============================================================
# 主流程
# ============================================================

def run_preprocess(dry_run: bool = False) -> dict:
    """
    运行预处理：分类 + 分块

    Args:
        dry_run: 如果为 True，不调用 GLM，只做分块

    Returns:
        汇总报告
    """
    files = collect_all_md_files()
    logger.info(f"共发现 {len(files)} 个 MD 文件")

    report = {
        "total_files": len(files),
        "skipped_bad": 0,
        "skipped_none": 0,
        "processed": 0,
        "total_chunks": 0,
        "classifications": [],
        "chunks": [],
    }

    for layer, filepath in files:
        filename = os.path.basename(filepath)

        # 跳过已知错误文件
        if is_known_bad(filepath):
            report["skipped_bad"] += 1
            logger.warning(f"  [BAD] [{layer}] {filename}: 已知内容错误")
            continue

        # 分类
        if dry_run:
            classification = {
                "filename": filename,
                "relevance": "high",
                "relevant_sections": None,
                "source": "dry_run",
            }
        else:
            try:
                classification = classify_file(filepath, layer)
            except Exception as e:
                logger.error(f"  [ERROR] [{layer}] {filename}: 分类失败 - {e}")
                classification = {
                    "filename": filename,
                    "relevance": "high",  # 分类失败时保守处理
                    "relevant_sections": None,
                    "source": "fallback",
                }

        report["classifications"].append(classification)

        # 跳过无关文件
        if classification["relevance"] == "none":
            report["skipped_none"] += 1
            logger.info(f"  [SKIP] [{layer}] {filename}: 无关")
            continue

        # 读取文件并分块
        with open(filepath, "r", encoding="utf-8") as f:
            text = f.read()

        relevant_sections = classification.get("relevant_sections")
        chunks = smart_chunk(text, filename, layer, relevant_sections)

        # 保存 chunks
        for i, chunk in enumerate(chunks):
            chunk_id = f"{layer}_{filename.replace('.md', '')}_{i}"
            chunk_file = os.path.join(
                config.CHUNKS_DIR, f"{chunk_id}.json"
            )

            # 始终写入 chunk 文件（Phase 2 依赖）
            with open(chunk_file, "w", encoding="utf-8") as f:
                json.dump(chunk, f, ensure_ascii=False, indent=2)

            chunk["chunk_id"] = chunk_id
            report["chunks"].append(chunk)

        report["processed"] += 1
        report["total_chunks"] += len(chunks)
        logger.info(
            f"  [CHUNK] [{layer}] {filename}: "
            f"{len(chunks)} 块 "
            f"(相关性: {classification['relevance']})"
        )

    # 保存分类结果
    if not dry_run:
        classify_file_path = os.path.join(config.OUTPUT_DIR, "classifications.json")
        with open(classify_file_path, "w", encoding="utf-8") as f:
            json.dump(report["classifications"], f, ensure_ascii=False, indent=2)

    stats = get_call_stats()
    logger.info(
        f"\n预处理汇总: "
        f"{report['total_files']} 文件, "
        f"{report['processed']} 已处理, "
        f"{report['skipped_bad']} 错误跳过, "
        f"{report['skipped_none']} 无关跳过, "
        f"{report['total_chunks']} 个文本块"
    )
    if not dry_run:
        logger.info(f"GLM 调用统计: {stats}")

    return report


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    import argparse

    parser = argparse.ArgumentParser(description="预处理：相关性分类 + 智能分块")
    parser.add_argument("--dry-run", action="store_true",
                        help="不调用 GLM，只做分块")
    args = parser.parse_args()

    print("=" * 60)
    print("Phase 1: 预处理与智能分块")
    print("=" * 60)
    if args.dry_run:
        print("【试运行模式】不调用 GLM API\n")

    report = run_preprocess(dry_run=args.dry_run)
