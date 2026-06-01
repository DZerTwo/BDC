"""
Phase 2: 分层定向知识抽取

读取 Phase 1 产出的 chunks，调用 GLM5.1 按层专用 Prompt 抽取三元组。
"""
import os
import json
import glob
import logging
from typing import Optional

import config
from glm_client import call_glm, get_call_stats
from prompts import get_prompts

logger = logging.getLogger(__name__)


def load_chunks(layer: Optional[str] = None) -> list:
    """
    加载预处理产出的 chunks

    Args:
        layer: 只加载指定层（如 "L1"），None 则加载全部

    Returns:
        chunk 字典列表
    """
    pattern = os.path.join(config.CHUNKS_DIR, "*.json")
    files = sorted(glob.glob(pattern))

    if layer:
        files = [f for f in files if os.path.basename(f).startswith(layer + "_")]

    chunks = []
    for f in files:
        with open(f, "r", encoding="utf-8") as fh:
            chunk = json.load(fh)
            chunk["_file"] = f
            chunks.append(chunk)

    return chunks


def extract_chunk(chunk: dict) -> dict:
    """
    对单个 chunk 调用 GLM 抽取三元组

    Args:
        chunk: Phase 1 产出的文本块

    Returns:
        抽取结果（包含 triples, key_definitions 等）
    """
    layer = chunk["layer"]
    filename = chunk["filename"]
    section = chunk.get("section", "")

    system_prompt, user_template = get_prompts(layer)

    user_prompt = user_template.format(
        filename=filename,
        section=section,
        text=chunk["raw_text"],
    )

    logger.info(
        f"  抽取 [{layer}] {filename} ({section}) "
        f"[{chunk['char_count']} 字符]"
    )

    result = call_glm(
        system_prompt,
        user_prompt,
        model=config.MODEL_EXTRACTION,
        temperature=config.EXTRACTION_TEMPERATURE,
        max_tokens=config.EXTRACTION_MAX_TOKENS,
    )

    normalize_structured_outputs(result)

    # 添加元数据
    result["_meta"] = {
        "filename": filename,
        "layer": layer,
        "section": section,
        "article_range": chunk.get("article_range", ""),
        "chunk_id": chunk.get("chunk_id", ""),
    }

    return result


def normalize_structured_outputs(result: dict) -> None:
    """
    将新增的业务本体结构化字段转成兼容 triples。

    这样 merge_validate.py 不需要知道 GLM 是直接输出 triples，
    还是通过 class_hierarchies/business_rules 输出本体知识。
    """
    triples = result.setdefault("triples", [])

    known_triples = {
        (
            t.get("subject", ""),
            t.get("relation", ""),
            t.get("object", ""),
        )
        for t in triples
    }

    def add_triple(triple: dict) -> None:
        key = (
            triple.get("subject", ""),
            triple.get("relation", ""),
            triple.get("object", ""),
        )
        if not key[0] or not key[1] or not key[2] or key in known_triples:
            return
        triples.append(triple)
        known_triples.add(key)

    for item in result.get("business_relations", []) or []:
        add_triple({
            "subject": item.get("subject", ""),
            "subject_type": item.get("subject_type", ""),
            "relation": item.get("relation", ""),
            "object": item.get("object", ""),
            "object_type": item.get("object_type", ""),
            "source_article": item.get("source", item.get("source_article", "")),
            "confidence": item.get("confidence", 0.9),
        })

    for item in result.get("business_entities", []) or []:
        name = item.get("name", "")
        source = item.get("source", "")
        if not name or not source:
            continue
        add_triple({
            "subject": name,
            "subject_type": item.get("type", ""),
            "relation": "来源条款",
            "object": source,
            "object_type": "法规条款",
            "source_article": source,
            "confidence": item.get("confidence", 0.9),
        })

    for item in result.get("required_materials", []) or []:
        reg_type = item.get("reg_type", "")
        source = item.get("source", "")
        confidence = item.get("confidence", 0.9)
        for material in item.get("materials", []) or []:
            add_triple({
                "subject": reg_type,
                "subject_type": "登记事项",
                "relation": "必要材料",
                "object": material,
                "object_type": "登记材料",
                "source_article": source,
                "confidence": confidence,
            })

    for item in result.get("classification_hierarchies", []) or []:
        items = item.get("items", []) or []
        by_code = {
            str(row.get("code", "")): row
            for row in items
            if row.get("code") is not None
        }
        for row in items:
            parent_code = str(row.get("parent_code", "") or "")
            if not parent_code or parent_code not in by_code:
                continue
            add_triple({
                "subject": row.get("name", ""),
                "subject_type": "不动产客体",
                "relation": "属于",
                "object": by_code[parent_code].get("name", ""),
                "object_type": "不动产客体",
                "source_article": row.get("source", item.get("system", "")),
                "confidence": row.get("confidence", 0.9),
            })

    for item in result.get("class_hierarchies", []) or []:
        child = item.get("child", "")
        parent = item.get("parent", "")
        if not child or not parent:
            continue
        add_triple({
            "subject": child,
            "subject_type": item.get("child_type", "不动产客体"),
            "relation": "属于",
            "object": parent,
            "object_type": item.get("parent_type", "不动产客体"),
            "source_article": item.get("source", ""),
            "confidence": item.get("confidence", 0.9),
        })

    for item in result.get("business_rules", []) or []:
        rule = item.get("rule", "")
        source = item.get("source", "")
        if not rule:
            continue
        legal_article = item.get("legal_article", source) or "未标明条款"
        add_triple({
            "subject": rule,
            "subject_type": "业务规则",
            "relation": "来源条款",
            "object": legal_article,
            "object_type": "法规条款",
            "source_article": source,
            "confidence": item.get("confidence", 0.9),
            "rule_type": item.get("rule_type", ""),
        })
        applies_to = item.get("applies_to", "")
        if applies_to:
            add_triple({
                "subject": rule,
                "subject_type": "业务规则",
                "relation": "关联",
                "object": applies_to,
                "object_type": "登记事项",
                "source_article": source,
                "confidence": item.get("confidence", 0.9),
                "rule_type": item.get("rule_type", ""),
            })


def extract_layer(layer: str, dry_run: bool = False) -> dict:
    """
    抽取某一整层的所有 chunks

    Args:
        layer: 层级标识 (L1/L2/L3/L4)
        dry_run: 试运行模式（不调用 API）

    Returns:
        该层的抽取结果汇总
    """
    chunks = load_chunks(layer)
    logger.info(f"[{layer}] 加载 {len(chunks)} 个文本块")

    results = []
    for i, chunk in enumerate(chunks):
        if dry_run:
            logger.info(
                f"  [DRY] [{layer}] {chunk['filename']} "
                f"({chunk.get('section', '')}) [{chunk['char_count']} 字符]"
            )
            results.append({
                "triples": [],
                "key_definitions": [],
                "_meta": {
                    "filename": chunk["filename"],
                    "layer": layer,
                    "section": chunk.get("section", ""),
                    "chunk_id": chunk.get("chunk_id", ""),
                },
            })
            continue

        try:
            result = extract_chunk(chunk)
            results.append(result)

            triple_count = len(result.get("triples", []))
            logger.info(f"    -> 抽取 {triple_count} 条三元组")

        except Exception as e:
            logger.error(
                f"  [ERROR] [{layer}] {chunk['filename']}: {e}"
            )
            results.append({
                "triples": [],
                "key_definitions": [],
                "_meta": {
                    "filename": chunk["filename"],
                    "layer": layer,
                    "section": chunk.get("section", ""),
                    "chunk_id": chunk.get("chunk_id", ""),
                },
                "_error": str(e),
            })

    # 保存该层结果
    output_file = os.path.join(
        config.RAW_TRIPLES_DIR, f"{layer}_triples.json"
    )
    if not dry_run:
        with open(output_file, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)

    # 统计
    total_triples = sum(len(r.get("triples", [])) for r in results)
    total_definitions = sum(len(r.get("key_definitions", [])) for r in results)
    errors = sum(1 for r in results if "_error" in r)

    summary = {
        "layer": layer,
        "chunks_processed": len(results),
        "errors": errors,
        "total_triples": total_triples,
        "total_definitions": total_definitions,
        "output_file": output_file,
    }

    logger.info(
        f"[{layer}] 完成: {len(results)} 块, "
        f"{total_triples} 条三元组, "
        f"{total_definitions} 条定义, "
        f"{errors} 个错误"
    )

    return summary


def run_extraction(
    layers: Optional[list] = None,
    dry_run: bool = False,
) -> dict:
    """
    运行全量抽取

    Args:
        layers: 要处理的层列表，None 则处理全部
        dry_run: 试运行模式

    Returns:
        汇总报告
    """
    if layers is None:
        layers = ["L1", "L2", "L3", "L4"]

    report = {
        "layers": {},
        "total_triples": 0,
        "total_definitions": 0,
        "total_errors": 0,
    }

    for layer in layers:
        logger.info(f"\n{'=' * 40}")
        logger.info(f"开始抽取 [{layer}]")
        logger.info(f"{'=' * 40}")

        summary = extract_layer(layer, dry_run=dry_run)
        report["layers"][layer] = summary
        report["total_triples"] += summary["total_triples"]
        report["total_definitions"] += summary["total_definitions"]
        report["total_errors"] += summary["errors"]

    stats = get_call_stats()
    report["api_stats"] = stats

    logger.info(f"\n{'=' * 40}")
    logger.info("抽取完成汇总")
    logger.info(f"{'=' * 40}")
    logger.info(f"  总三元组数: {report['total_triples']}")
    logger.info(f"  总定义数: {report['total_definitions']}")
    logger.info(f"  总错误数: {report['total_errors']}")
    if not dry_run:
        logger.info(f"  API 调用: {stats}")

    # 保存汇总报告
    if not dry_run:
        report_file = os.path.join(config.OUTPUT_DIR, "extraction_report.json")
        with open(report_file, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)

    return report


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    import argparse

    parser = argparse.ArgumentParser(description="Phase 2: 分层知识抽取")
    parser.add_argument(
        "--layer", "-l",
        choices=["L1", "L2", "L3", "L4"],
        help="只处理指定层（默认处理全部）",
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="试运行：不调用 GLM API")
    args = parser.parse_args()

    print("=" * 60)
    print("Phase 2: 分层定向知识抽取")
    print("=" * 60)
    if args.dry_run:
        print("【试运行模式】不调用 GLM API\n")

    layers = [args.layer] if args.layer else None
    run_extraction(layers=layers, dry_run=args.dry_run)
