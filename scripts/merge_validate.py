"""
Phase 3: 实体归一化、去重、合并与验证

将 Phase 2 各层抽取的原始三元组进行：
1. 实体名称归一化（合并同义词/别名）
2. 三元组去重
3. 完整性校验
4. 导出最终图谱数据
"""
import os
import re
import json
import glob
import logging
from collections import defaultdict, Counter
from typing import Optional

import config
from ontology import (
    ENTITY_TYPES, RELATION_TYPES, ENTITY_ALIASES,
    LAYER_ENTITY_TYPES, LAYER_RELATION_TYPES,
    LAYERS, LAYER_DEPENDENCIES,
    BUSINESS_ONTOLOGY_SEED_NODES, BUSINESS_ONTOLOGY_SEED_EDGES,
    BUSINESS_COMPLETENESS_REQUIREMENTS,
    get_entity_code, get_relation_code,
)
from glm_client import call_glm, get_call_stats
from prompts import get_normalize_prompts, get_validate_prompts

logger = logging.getLogger(__name__)


def _append_business_structured_triples(result: dict, layer: str, meta: dict,
                                        all_triples: list) -> None:
    """把新版业务本体结构化字段转成兼容 triples。"""
    def append(triple: dict) -> None:
        if not triple.get("subject") or not triple.get("relation") or not triple.get("object"):
            return
        triple["_layer"] = layer
        triple["_source_file"] = meta.get("filename", "")
        triple["_source_section"] = meta.get("section", "")
        all_triples.append(triple)

    for item in result.get("business_relations", []) or []:
        append({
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
        append({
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
            append({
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
            append({
                "subject": row.get("name", ""),
                "subject_type": "不动产客体",
                "relation": "属于",
                "object": by_code[parent_code].get("name", ""),
                "object_type": "不动产客体",
                "source_article": row.get("source", item.get("system", "")),
                "confidence": row.get("confidence", 0.9),
            })


# ============================================================
# 1. 加载原始三元组
# ============================================================

def load_raw_triples(layers: Optional[list] = None) -> tuple:
    """
    加载 Phase 2 产出的原始三元组

    Args:
        layers: 要加载的层级列表，None 表示加载全部

    Returns:
        (三元组列表, 原始结果列表)
        - 三元组列表: 带 _meta 来源信息的三元组
        - 原始结果列表: 完整的抽取结果（包含 key_definitions 等）
    """
    if layers is None:
        layers = ["L1", "L2", "L3", "L4"]

    all_triples = []
    all_results = []
    for layer in layers:
        filepath = os.path.join(config.RAW_TRIPLES_DIR, f"{layer}_triples.json")
        if not os.path.exists(filepath):
            logger.warning(f"文件不存在: {filepath}")
            continue

        with open(filepath, "r", encoding="utf-8") as f:
            results = json.load(f)

        all_results.extend(results)  # 保留完整结果

        for result in results:
            meta = result.get("_meta", {})
            for triple in result.get("triples", []):
                triple["_layer"] = layer
                triple["_source_file"] = meta.get("filename", "")
                triple["_source_section"] = meta.get("section", "")
                all_triples.append(triple)

            # 兼容新版 Prompt 的结构化输出：业务关系、材料、分类层级、类层级和业务规则。
            _append_business_structured_triples(result, layer, meta, all_triples)

            for item in result.get("class_hierarchies", []) or []:
                child = item.get("child", "")
                parent = item.get("parent", "")
                if not child or not parent:
                    continue
                all_triples.append({
                    "subject": child,
                    "subject_type": item.get("child_type", "不动产客体"),
                    "relation": "属于",
                    "object": parent,
                    "object_type": item.get("parent_type", "不动产客体"),
                    "source_article": item.get("source", ""),
                    "confidence": item.get("confidence", 0.9),
                    "_layer": layer,
                    "_source_file": meta.get("filename", ""),
                    "_source_section": meta.get("section", ""),
                })

            for item in result.get("business_rules", []) or []:
                rule = item.get("rule", "")
                source = item.get("source", "")
                if not rule:
                    continue
                all_triples.append({
                    "subject": rule,
                    "subject_type": "业务规则",
                    "relation": "来源条款",
                    "object": item.get("legal_article", source) or "未标明条款",
                    "object_type": "法规条款",
                    "source_article": source,
                    "confidence": item.get("confidence", 0.9),
                    "rule_type": item.get("rule_type", ""),
                    "_layer": layer,
                    "_source_file": meta.get("filename", ""),
                    "_source_section": meta.get("section", ""),
                })

    logger.info(f"共加载 {len(all_triples)} 条原始三元组")
    return all_triples, all_results


# ============================================================
# 1.5 收集定义（属性图谱增强）
# ============================================================

def collect_definitions(all_results: list, alias_map: dict = None) -> dict:
    """
    从原始抽取结果中收集所有 key_definitions，按实体名聚合

    Args:
        all_results: load_raw_triples 返回的原始结果列表
        alias_map: 别名映射表（用于归一化术语名）

    Returns:
        {实体名: [定义列表]}
    """
    definitions_map = defaultdict(list)

    for result in all_results:
        meta = result.get("_meta", {})
        layer = meta.get("layer", "")
        filename = meta.get("filename", "")

        for defn in result.get("key_definitions", []):
            term = defn.get("term", "")
            if not term:
                continue

            # 归一化术语名（如果提供了 alias_map）
            if alias_map:
                term = normalize_entity_name(term, alias_map)

            definitions_map[term].append({
                "definition": defn.get("definition", ""),
                "source_article": defn.get("source", ""),
                "source_file": filename,
                "layer": layer,
            })

        for entity in result.get("business_entities", []) or []:
            term = entity.get("name", "")
            if not term:
                continue

            if alias_map:
                term = normalize_entity_name(term, alias_map)

            definition = entity.get("definition", "")
            if not definition:
                definition = entity.get("type", "")

            definitions_map[term].append({
                "definition": definition,
                "source_article": entity.get("source", ""),
                "source_file": filename,
                "layer": layer,
                "entity_type": entity.get("type", ""),
            })

    # 转换为普通 dict
    result = {k: v for k, v in definitions_map.items() if v}

    logger.info(f"收集到 {len(result)} 个实体的定义（共 {sum(len(v) for v in result.values())} 条）")
    return result


def select_best_definition(defs: list) -> dict:
    """
    从多个定义中选择最权威的一个

    策略：
    1. 优先选择上位法层级的定义（L1 > L2 > L3 > L4）
    2. 同一层级内选择最长的定义（通常更完整）

    Args:
        defs: 定义列表

    Returns:
        最佳定义
    """
    if not defs:
        return {}

    layer_priority = {"L1": 1, "L2": 2, "L3": 3, "L4": 4}

    # 按层级优先级排序，同层级按定义长度降序
    def sort_key(d):
        layer = d.get("layer", "L9")
        priority = layer_priority.get(layer, 99)
        length = len(d.get("definition", ""))
        return (priority, -length)

    sorted_defs = sorted(defs, key=sort_key)
    return sorted_defs[0]


# ============================================================
# 2. 实体归一化
# ============================================================

def build_alias_map() -> dict:
    """
    构建别名 → 规范名称 的映射表

    初始来自 ontology.py 中的 ENTITY_ALIASES，后续由 GLM 扩展
    """
    alias_map = {}
    for canonical, aliases in ENTITY_ALIASES.items():
        alias_map[canonical] = canonical  # 自身映射
        for alias in aliases:
            alias_map[alias] = canonical
    return alias_map


def normalize_entity_name(name: str, alias_map: dict) -> str:
    """将实体名称归一化为规范名称"""
    if name in alias_map:
        return alias_map[name]

    # 尝试去掉书名号后匹配
    stripped = re.sub(r"[《》]", "", name)
    if stripped in alias_map:
        return alias_map[stripped]

    # 尝试去掉空格后匹配
    no_space = name.replace(" ", "").replace("　", "")
    if no_space in alias_map:
        return alias_map[no_space]

    return name  # 未找到匹配，保持原名


def normalize_all_triples(triples: list, alias_map: dict) -> list:
    """对所有三元组进行实体名称归一化"""
    normalized_count = 0
    for t in triples:
        orig_subj = t.get("subject", "")
        orig_obj = t.get("object", "")

        t["subject"] = normalize_entity_name(orig_subj, alias_map)
        t["object"] = normalize_entity_name(orig_obj, alias_map)

        if t["subject"] != orig_subj or t["object"] != orig_obj:
            normalized_count += 1

    logger.info(f"归一化了 {normalized_count} 条三元组中的实体名称")
    return triples


def glm_review_entities(triples: list) -> dict:
    """
    调用 GLM 审核实体名称，发现新的同义词

    Returns:
        GLM 的归一化建议
    """
    # 收集所有唯一实体名
    entities = set()
    for t in triples:
        entities.add((t["subject"], t.get("subject_type", "")))
        entities.add((t["object"], t.get("object_type", "")))

    entity_list = "\n".join(
        f"- {name} (类型: {etype})" for name, etype in sorted(entities)
    )

    system_prompt, user_template = get_normalize_prompts()
    user_prompt = user_template.format(entity_list=entity_list)

    result = call_glm(
        system_prompt, user_prompt,
        model=config.MODEL_EXTRACTION,
        max_tokens=8192,
    )

    return result


# ============================================================
# 3. 三元组去重
# ============================================================

def deduplicate_triples(triples: list) -> tuple:
    """
    三元组去重

    去重时合并来源信息为数组，支持属性图谱的多来源追溯

    Returns:
        (去重后的三元组列表, 去重统计)
    """
    seen = {}  # (subject, relation, object) -> triple
    duplicates = 0

    for t in triples:
        key = (t["subject"], t["relation"], t["object"])
        if key in seen:
            # 合并来源信息
            existing = seen[key]

            # 构建来源数组（属性图谱增强）
            if "source_articles" not in existing:
                existing["source_articles"] = [existing.get("source_article", "")]
                existing["source_files"] = [existing.get("_source_file", "")]
                existing["source_layers"] = [existing.get("_layer", "")]

            existing["source_articles"].append(t.get("source_article", ""))
            existing["source_files"].append(t.get("_source_file", ""))
            existing["source_layers"].append(t.get("_layer", ""))

            # 向后兼容：保持 _sources 数组
            if "_sources" not in existing:
                existing["_sources"] = [{
                    "layer": existing.get("_layer", ""),
                    "file": existing.get("_source_file", ""),
                    "article": existing.get("source_article", ""),
                }]
            existing["_sources"].append({
                "layer": t.get("_layer", ""),
                "file": t.get("_source_file", ""),
                "article": t.get("source_article", ""),
            })

            # 取更高的置信度
            if t.get("confidence", 0) > existing.get("confidence", 0):
                existing["confidence"] = t["confidence"]
            duplicates += 1
        else:
            seen[key] = t

    deduped = list(seen.values())
    stats = {
        "before": len(triples),
        "after": len(deduped),
        "duplicates_removed": duplicates,
    }

    logger.info(f"去重: {stats['before']} → {stats['after']} "
                f"(移除 {duplicates} 条重复)")

    return deduped, stats


# ============================================================
# 4. 类型校验
# ============================================================

def validate_triple_types(triple: dict) -> list:
    """
    校验三元组的实体类型和关系类型是否在本体定义范围内

    Returns:
        问题列表（空=无问题）
    """
    issues = []
    layer = triple.get("_layer", "")

    subj_type = triple.get("subject_type", "")
    obj_type = triple.get("object_type", "")
    relation = triple.get("relation", "")

    # 检查实体类型
    allowed_entities = LAYER_ENTITY_TYPES.get(layer, list(ENTITY_TYPES.keys()))
    if subj_type and subj_type not in allowed_entities and subj_type not in ENTITY_TYPES:
        issues.append(f"主体类型 '{subj_type}' 不在本体定义中")
    if obj_type and obj_type not in allowed_entities and obj_type not in ENTITY_TYPES:
        issues.append(f"客体类型 '{obj_type}' 不在本体定义中")

    # 检查关系类型
    allowed_relations = LAYER_RELATION_TYPES.get(layer, list(RELATION_TYPES.keys()))
    if relation and relation not in allowed_relations and relation not in RELATION_TYPES:
        issues.append(f"关系类型 '{relation}' 不在本体定义中")

    return issues


# ============================================================
# 5. 完整性校验
# ============================================================

def check_completeness(triples: list) -> dict:
    """
    检查知识图谱的完整性

    Returns:
        校验报告
    """
    # 收集统计
    entity_counter = Counter()
    relation_counter = Counter()
    entity_type_counter = Counter()
    layer_counter = Counter()
    nodes = set()

    for t in triples:
        nodes.add(t["subject"])
        nodes.add(t["object"])
        entity_counter[t["subject"]] += 1
        entity_counter[t["object"]] += 1
        relation_counter[t["relation"]] += 1
        entity_type_counter[t.get("subject_type", "unknown")] += 1
        entity_type_counter[t.get("object_type", "unknown")] += 1
        layer_counter[t.get("_layer", "unknown")] += 1

    # 检查关键实体是否存在
    checks = {}

    # 暂行条例第5条的10种权利
    required_rights = [
        "集体土地所有权", "房屋所有权", "森林林木所有权",
        "土地承包经营权", "建设用地使用权", "宅基地使用权",
        "海域使用权", "地役权", "抵押权",
    ]
    found_rights = [r for r in required_rights if r in nodes]
    missing_rights = [r for r in required_rights if r not in nodes]
    checks["required_rights"] = {
        "found": found_rights,
        "missing": missing_rights,
        "pass": len(missing_rights) == 0,
    }

    # 暂行条例第3条的8种登记类型
    required_reg_types = [
        "首次登记", "变更登记", "转移登记", "注销登记",
        "更正登记", "异议登记", "预告登记", "查封登记",
    ]
    found_regs = [r for r in required_reg_types if r in nodes]
    missing_regs = [r for r in required_reg_types if r not in nodes]
    checks["required_reg_types"] = {
        "found": found_regs,
        "missing": missing_regs,
        "pass": len(missing_regs) == 0,
    }

    # 核心程序环节
    required_steps = ["申请", "受理", "审核", "登簿"]
    found_steps = [s for s in required_steps if s in nodes]
    missing_steps = [s for s in required_steps if s not in nodes]
    checks["required_steps"] = {
        "found": found_steps,
        "missing": missing_steps,
        "pass": len(missing_steps) == 0,
    }

    # 跨层 IMPLEMENTS 关系
    implements_triples = [
        t for t in triples if t["relation"] in ("细化实施", "IMPLEMENTS")
    ]
    checks["cross_layer_implements"] = {
        "count": len(implements_triples),
        "pass": len(implements_triples) >= 3,
        "examples": [
            f"{t['subject']} → {t['object']}"
            for t in implements_triples[:5]
        ],
    }

    # 适用客体关系
    applies_triples = [
        t for t in triples if t["relation"] in ("适用客体", "APPLIES_TO")
    ]
    checks["applies_to"] = {
        "count": len(applies_triples),
        "pass": len(applies_triples) >= 3,
    }

    # 政策支持关系
    supports_triples = [
        t for t in triples if t["relation"] in ("政策支持", "SUPPORTS")
    ]
    checks["policy_supports"] = {
        "count": len(supports_triples),
        "pass": len(supports_triples) >= 1,
    }

    # 业务本体覆盖检查
    required_entity_types = BUSINESS_COMPLETENESS_REQUIREMENTS["core_entity_types"]
    found_entity_types = [
        entity_type for entity_type in required_entity_types
        if entity_type_counter.get(entity_type, 0) > 0
    ]
    missing_entity_types = [
        entity_type for entity_type in required_entity_types
        if entity_type_counter.get(entity_type, 0) == 0
    ]
    checks["business_entity_types"] = {
        "found": found_entity_types,
        "missing": missing_entity_types,
        "pass": len(missing_entity_types) == 0,
    }

    required_relations = BUSINESS_COMPLETENESS_REQUIREMENTS["core_relations"]
    found_relations = [
        relation for relation in required_relations
        if relation_counter.get(relation, 0) > 0
    ]
    missing_relations = [
        relation for relation in required_relations
        if relation_counter.get(relation, 0) == 0
    ]
    checks["business_relations"] = {
        "found": found_relations,
        "missing": missing_relations,
        "pass": len(missing_relations) == 0,
    }

    core_matters = BUSINESS_COMPLETENESS_REQUIREMENTS["core_matters"]
    found_matters = [matter for matter in core_matters if matter in nodes]
    missing_matters = [matter for matter in core_matters if matter not in nodes]
    checks["business_core_matters"] = {
        "found": found_matters,
        "missing": missing_matters,
        "pass": len(missing_matters) == 0,
    }

    core_materials = BUSINESS_COMPLETENESS_REQUIREMENTS["core_materials"]
    found_materials = [material for material in core_materials if material in nodes]
    missing_materials = [material for material in core_materials if material not in nodes]
    checks["business_core_materials"] = {
        "found": found_materials,
        "missing": missing_materials,
        "pass": len(missing_materials) == 0,
    }

    business_rule_triples = [
        t for t in triples
        if t.get("subject_type") == "业务规则" or t.get("relation") == "来源条款"
    ]
    checks["business_rules_with_basis"] = {
        "count": len(business_rule_triples),
        "pass": len(business_rule_triples) >= 3,
        "examples": [
            f"{t['subject']} → {t['object']}"
            for t in business_rule_triples[:5]
        ],
    }

    report = {
        "total_nodes": len(nodes),
        "total_edges": len(triples),
        "entity_types": dict(entity_type_counter),
        "relation_types": dict(relation_counter),
        "layer_distribution": dict(layer_counter),
        "top_nodes": entity_counter.most_common(20),
        "completeness_checks": checks,
    }

    # 总结
    all_pass = all(c.get("pass", False) for c in checks.values())
    report["all_checks_pass"] = all_pass

    return report


BUSINESS_ENTITY_TYPE_SET = {
    "不动产客体", "登记事项", "审批事项", "办理流程", "审批流程", "流程环节",
    "登记材料", "登记机构", "业务主体", "业务结果", "业务规则",
    "执法案件", "招标项目", "财政合同", "行政区域", "法规条款",
}

BUSINESS_RELATION_SET = {
    "属于", "包含事项", "包含环节", "前置环节", "必要材料", "办理机构",
    "发起", "办理", "管辖", "前置条件", "产生结果", "依据法规",
    "来源条款", "关联",
}


def summarize_business_extraction(nodes_list: list, edges_list: list) -> dict:
    """区分原文抽取业务知识和种子本体补齐，避免完整性误判。"""
    non_seed_nodes = [n for n in nodes_list if not n.get("is_seed")]
    non_seed_edges = [e for e in edges_list if not e.get("is_seed")]
    seed_nodes = [n for n in nodes_list if n.get("is_seed")]
    seed_edges = [e for e in edges_list if e.get("is_seed")]

    extracted_business_nodes = [
        n for n in non_seed_nodes
        if n.get("type") in BUSINESS_ENTITY_TYPE_SET
    ]
    extracted_business_edges = [
        e for e in non_seed_edges
        if e.get("relation") in BUSINESS_RELATION_SET
    ]
    rule_edges_with_basis = [
        e for e in non_seed_edges
        if e.get("relation") == "来源条款"
        and e.get("source")
        and e.get("target")
    ]

    return {
        "extracted_business_nodes": len(extracted_business_nodes),
        "extracted_business_edges": len(extracted_business_edges),
        "seed_nodes": len(seed_nodes),
        "seed_edges": len(seed_edges),
        "seed_node_ratio": round(len(seed_nodes) / max(len(nodes_list), 1), 4),
        "seed_edge_ratio": round(len(seed_edges) / max(len(edges_list), 1), 4),
        "rules_with_legal_basis_extracted": len(rule_edges_with_basis),
        "business_relation_distribution": dict(Counter(
            e["relation"] for e in extracted_business_edges
        )),
    }


def graph_to_triples(nodes_list: list, edges_list: list) -> list:
    """将导出的节点/边列表转换为轻量 triples，用于展示图谱完整性统计。"""
    node_types = {n["name"]: n.get("type", "unknown") for n in nodes_list}
    triples = []
    for e in edges_list:
        triples.append({
            "subject": e["source"],
            "subject_type": node_types.get(e["source"], "unknown"),
            "relation": e["relation"],
            "object": e["target"],
            "object_type": node_types.get(e["target"], "unknown"),
            "_layer": e.get("layer", ""),
            "source_article": e.get("source_article", ""),
            "confidence": e.get("confidence", 0),
        })
    return triples


# ============================================================
# 6. Layer 节点注入
# ============================================================

def inject_layer_nodes_and_edges(nodes_dict: dict, edges_list: list) -> tuple:
    """
    自动注入 4 个 Layer 骨架节点和层间 DEPENDS_ON 边。

    Layer 节点不由 GLM 抽取，而是在导出阶段自动添加，
    确保 Neo4j 中能看到清晰的四层依赖结构。

    节点 ID 使用中文全名（如"上位法律层"），与 GLM 抽取的
    所属层级（BELONGS_TO）关系的目标端保持一致。

    Args:
        nodes_dict: 已有的节点字典 {name: node_dict}
        edges_list: 已有的边列表

    Returns:
        (更新后的 nodes_dict, 更新后的 edges_list)
    """
    # 注入 4 个 Layer 节点（用中文全名作为 ID，匹配 GLM 输出）
    for layer_code, layer_info in LAYERS.items():
        layer_name = layer_info["name"]  # 如 "上位法律层"
        node = {
            "id": layer_name,
            "name": layer_name,
            "type": "层级",
            "type_code": "Layer",
            "layers": [layer_code],
            "sources": [],
            "degree": 0,
            "layer_code": layer_code,
            "full_name": layer_info["full_name"],
            "description": layer_info["description"],
            "level": layer_info["level"],
        }
        nodes_dict[layer_name] = node

    # 注入层间 DEPENDS_ON 边（使用中文全名作为 source/target）
    # 先建立 layer_code → name 的映射
    code_to_name = {code: info["name"] for code, info in LAYERS.items()}

    edge_idx = len(edges_list)
    for dep in LAYER_DEPENDENCIES:
        from_name = code_to_name[dep["from"]]
        to_name = code_to_name[dep["to"]]

        edge = {
            "id": f"e_layer_{edge_idx}",
            "source": from_name,
            "target": to_name,
            "relation": "层间依赖",
            "relation_code": "DEPENDS_ON",
            "source_article": "",
            "confidence": 1.0,
            "layer": "",
            "source_file": "",
            "description": dep["desc"],
        }
        edges_list.append(edge)
        edge_idx += 1

        # 更新 Layer 节点的 degree
        if from_name in nodes_dict:
            nodes_dict[from_name]["degree"] += 1
        if to_name in nodes_dict:
            nodes_dict[to_name]["degree"] += 1

    logger.info(f"注入了 {len(LAYERS)} 个 Layer 节点和 "
                f"{len(LAYER_DEPENDENCIES)} 条层间依赖边")

    return nodes_dict, edges_list


def inject_business_ontology_seed(nodes_dict: dict, edges_list: list) -> tuple:
    """
    注入业务本体种子节点和边。

    这些节点/边是可汇报展示的业务本体骨架，用于避免图谱只呈现
    “法规文件索引”。后续 GLM 抽取结果会继续补充来源、定义和证据。
    """
    for seed in BUSINESS_ONTOLOGY_SEED_NODES:
        name = seed["name"]
        if name not in nodes_dict:
            nodes_dict[name] = {
                "id": name,
                "name": name,
                "type": seed["type"],
                "type_code": get_entity_code(seed["type"]),
                "layers": set(["Ontology"]),
                "sources": [],
                "degree": 0,
                "is_seed": True,
            }
        else:
            nodes_dict[name]["is_seed"] = nodes_dict[name].get("is_seed", False) or True
            layers = nodes_dict[name].setdefault("layers", set())
            if isinstance(layers, set):
                layers.add("Ontology")

        if seed.get("definition") and not nodes_dict[name].get("definition"):
            nodes_dict[name]["definition"] = seed["definition"]

    edge_idx = len(edges_list)
    existing = {
        (edge["source"], edge["relation"], edge["target"])
        for edge in edges_list
    }
    for source, relation, target in BUSINESS_ONTOLOGY_SEED_EDGES:
        if (source, relation, target) in existing:
            continue
        if source not in nodes_dict or target not in nodes_dict:
            continue
        edge = {
            "id": f"e_ontology_{edge_idx}",
            "source": source,
            "target": target,
            "relation": relation,
            "relation_code": get_relation_code(relation),
            "source_article": "业务本体种子",
            "confidence": 1.0,
            "layer": "Ontology",
            "source_file": "ontology.py",
            "is_seed": True,
        }
        edges_list.append(edge)
        nodes_dict[source]["degree"] += 1
        nodes_dict[target]["degree"] += 1
        edge_idx += 1

    logger.info(f"注入了 {len(BUSINESS_ONTOLOGY_SEED_NODES)} 个业务本体种子节点和 "
                f"{len(BUSINESS_ONTOLOGY_SEED_EDGES)} 条业务本体种子边")

    return nodes_dict, edges_list


# ============================================================
# 7. Neo4j Cypher 导出
# ============================================================

def _cypher_escape(s: str) -> str:
    """转义 Cypher 字符串中的特殊字符"""
    if not s:
        return ""
    s = s.replace("\\", "\\\\")
    s = s.replace("'", "\\'")
    s = s.replace('"', '\\"')
    s = s.replace("\n", "\\n")
    s = s.replace("\r", "\\r")
    return s


def _cypher_props(props: dict) -> str:
    """将字典转换为 Cypher 属性字符串"""
    parts = []
    for k, v in props.items():
        if v is None or v == "" or v == []:
            continue
        if isinstance(v, (int, float)):
            parts.append(f"{k}: {v}")
        elif isinstance(v, list):
            items = ", ".join(f"'{_cypher_escape(str(i))}'" for i in v)
            parts.append(f"{k}: [{items}]")
        else:
            parts.append(f"{k}: '{_cypher_escape(str(v))}'")
    return "{" + ", ".join(parts) + "}" if parts else "{}"


def export_neo4j_cypher(nodes_list: list, edges_list: list,
                        output_dir: str) -> str:
    """
    生成 Neo4j Cypher 导入脚本

    产出文件：
    - neo4j_import.cypher: 完整导入脚本（约束 + 节点 + 边）
    - neo4j_nodes.cypher: 仅节点创建
    - neo4j_edges.cypher: 仅边创建

    Returns:
        主 Cypher 文件路径
    """
    os.makedirs(output_dir, exist_ok=True)

    lines_header = [
        "// ============================================================",
        "// 不动产登记知识图谱 - Neo4j 导入脚本",
        "// 由 merge_validate.py 自动生成",
        "// ============================================================",
        "",
        "// === Step 1: 创建约束（保证唯一性）===",
    ]

    # 为每种实体类型创建唯一约束
    entity_codes = set()
    for n in nodes_list:
        code = n.get("type_code", "Unknown")
        if code:
            entity_codes.add(code)

    for code in sorted(entity_codes):
        lines_header.append(
            f"CREATE CONSTRAINT IF NOT EXISTS FOR (n:{code}) "
            f"REQUIRE n.name IS UNIQUE;"
        )

    lines_header.append("")
    lines_header.append("// === Step 2: 创建节点 ===")
    lines_header.append("")

    # 生成节点创建语句
    lines_nodes = []
    for n in nodes_list:
        type_code = n.get("type_code", "Entity")
        props = {
            "name": n["name"],
            "type": n.get("type", ""),
        }
        # 添加可选属性
        if n.get("full_name"):
            props["full_name"] = n["full_name"]
        if n.get("description"):
            props["description"] = n["description"]
        if n.get("level"):
            props["level"] = n["level"]
        if n.get("layers"):
            props["layers"] = n["layers"]
        if n.get("degree"):
            props["degree"] = n["degree"]
        if n.get("doc_type"):
            props["doc_type"] = n["doc_type"]
        if n.get("element_type"):
            props["element_type"] = n["element_type"]
        if n.get("layer_code"):
            props["layer_code"] = n["layer_code"]
        # 属性图谱增强：定义和同义词
        if n.get("definition"):
            props["definition"] = n["definition"]
        if n.get("definition_source"):
            props["definition_source"] = n["definition_source"]
        if n.get("definition_files"):
            props["definition_files"] = n["definition_files"]
        if n.get("synonyms"):
            props["synonyms"] = n["synonyms"]
        if n.get("is_seed"):
            props["is_seed"] = n["is_seed"]

        props_str = _cypher_props(props)
        lines_nodes.append(f"MERGE (:{type_code} {props_str});")

    # 写入 neo4j_nodes.cypher
    nodes_cypher_file = os.path.join(output_dir, "neo4j_nodes.cypher")
    with open(nodes_cypher_file, "w", encoding="utf-8") as f:
        f.write("\n".join(lines_nodes))
        f.write("\n")

    # 生成边创建语句
    lines_edges = [
        "// === Step 3: 创建关系 ===",
        "",
    ]

    for e in edges_list:
        relation_code = e.get("relation_code", "RELATED_TO")
        src = _cypher_escape(e["source"])
        tgt = _cypher_escape(e["target"])

        props = {}
        if e.get("source_article"):
            props["source_article"] = e["source_article"]
        if e.get("confidence"):
            props["confidence"] = e["confidence"]
        if e.get("layer"):
            props["layer"] = e["layer"]
        if e.get("source_file"):
            props["source_file"] = e["source_file"]
        if e.get("description"):
            props["description"] = e["description"]
        if e.get("is_seed"):
            props["is_seed"] = e["is_seed"]
        # 属性图谱增强：多来源追溯
        if e.get("source_articles"):
            props["source_articles"] = e["source_articles"]
        if e.get("source_files"):
            props["source_files"] = e["source_files"]

        props_str = _cypher_props(props) if props else ""
        edge_part = f"-[:{relation_code}"
        if props_str != "{}":
            edge_part += f" {props_str}"
        edge_part += "]->"

        lines_edges.append(
            f"MATCH (a {{name: '{src}'}}), (b {{name: '{tgt}'}}) "
            f"MERGE (a){edge_part}(b);"
        )

    # 写入 neo4j_edges.cypher
    edges_cypher_file = os.path.join(output_dir, "neo4j_edges.cypher")
    with open(edges_cypher_file, "w", encoding="utf-8") as f:
        f.write("\n".join(lines_edges))
        f.write("\n")

    # 合并为完整导入脚本
    full_cypher_file = os.path.join(output_dir, "neo4j_import.cypher")
    with open(full_cypher_file, "w", encoding="utf-8") as f:
        f.write("\n".join(lines_header))
        f.write("\n")
        f.write("\n".join(lines_nodes))
        f.write("\n\n")
        f.write("\n".join(lines_edges))
        f.write("\n\n")
        f.write("// === 完成 ===\n")
        f.write(f"// 节点总数: {len(nodes_list)}\n")
        f.write(f"// 边总数: {len(edges_list)}\n")

    logger.info(f"Neo4j Cypher 脚本已导出:")
    logger.info(f"  完整脚本: {full_cypher_file}")
    logger.info(f"  节点脚本: {nodes_cypher_file}")
    logger.info(f"  边脚本:   {edges_cypher_file}")

    return full_cypher_file


# ============================================================
# 8. 导出最终图谱
# ============================================================

def export_graph(triples: list, definitions_map: dict = None, output_dir: str = None) -> dict:
    """
    导出最终知识图谱数据（属性图谱增强版）

    产出文件：
    - nodes.json: 节点表（含 Layer 节点，含 definition/synonyms 属性）
    - edges.json: 边表（含 DEPENDS_ON 层间依赖边，含 source_articles 数组）
    - nodes.csv / edges.csv: CSV 格式（方便导入 Gephi 等工具）
    - neo4j_import.cypher: Neo4j Cypher 导入脚本
    - graph_summary.json: 图谱汇总

    Args:
        triples: 去重后的三元组列表
        definitions_map: 实体定义映射表（由 collect_definitions 生成）
        output_dir: 输出目录
    """
    if output_dir is None:
        output_dir = config.FINAL_DIR

    os.makedirs(output_dir, exist_ok=True)

    # 构建节点表
    nodes_dict = {}
    for t in triples:
        # Subject node
        subj = t["subject"]
        if subj not in nodes_dict:
            nodes_dict[subj] = {
                "id": subj,
                "name": subj,
                "type": t.get("subject_type", "unknown"),
                "type_code": get_entity_code(t.get("subject_type", "")),
                "layers": set(),
                "sources": [],
                "degree": 0,
            }
        nodes_dict[subj]["layers"].add(t.get("_layer", ""))
        nodes_dict[subj]["degree"] += 1

        # Object node
        obj = t["object"]
        if obj not in nodes_dict:
            nodes_dict[obj] = {
                "id": obj,
                "name": obj,
                "type": t.get("object_type", "unknown"),
                "type_code": get_entity_code(t.get("object_type", "")),
                "layers": set(),
                "sources": [],
                "degree": 0,
            }
        nodes_dict[obj]["layers"].add(t.get("_layer", ""))
        nodes_dict[obj]["degree"] += 1

    # ===== 属性图谱增强：合并定义和同义词 =====
    if definitions_map:
        for node_name, node in nodes_dict.items():
            if node_name in definitions_map:
                defs = definitions_map[node_name]
                best = select_best_definition(defs)
                if best:
                    node["definition"] = best.get("definition", "")
                    node["definition_source"] = best.get("source_article", "")
                    # 所有来源文件
                    node["definition_files"] = list(set(d.get("source_file", "") for d in defs if d.get("source_file")))

        logger.info(f"已合并定义到 {sum(1 for n in nodes_dict.values() if 'definition' in n)} 个节点")

    # 从 ENTITY_ALIASES 添加同义词
    for canonical, aliases in ENTITY_ALIASES.items():
        if canonical in nodes_dict:
            nodes_dict[canonical]["synonyms"] = aliases

    # 构建边表（含 source_articles 数组）
    edges_list = []
    for i, t in enumerate(triples):
        edge = {
            "id": f"e_{i}",
            "source": t["subject"],
            "target": t["object"],
            "relation": t["relation"],
                "relation_code": get_relation_code(t["relation"]),
                "source_article": t.get("source_article", ""),
                "confidence": t.get("confidence", 0),
                "layer": t.get("_layer", ""),
                "source_file": t.get("_source_file", ""),
            }
        if t.get("rule_type"):
            edge["rule_type"] = t["rule_type"]
        # 属性图谱增强：多来源追溯
        if t.get("source_articles"):
            edge["source_articles"] = t["source_articles"]
            edge["source_files"] = t.get("source_files", [])
            edge["source_layers"] = t.get("source_layers", [])
        edges_list.append(edge)

    # 注入 Layer 骨架节点和 DEPENDS_ON 层间依赖边
    nodes_dict, edges_list = inject_layer_nodes_and_edges(
        nodes_dict, edges_list
    )

    # 注入业务本体骨架，支撑汇报展示和本体完整性校验
    nodes_dict, edges_list = inject_business_ontology_seed(
        nodes_dict, edges_list
    )

    # set → list for JSON serialization
    nodes_list = []
    for node in nodes_dict.values():
        if isinstance(node["layers"], set):
            node["layers"] = sorted(node["layers"])
        nodes_list.append(node)

    # 写入文件
    nodes_file = os.path.join(output_dir, "nodes.json")
    edges_file = os.path.join(output_dir, "edges.json")

    with open(nodes_file, "w", encoding="utf-8") as f:
        json.dump(nodes_list, f, ensure_ascii=False, indent=2)

    with open(edges_file, "w", encoding="utf-8") as f:
        json.dump(edges_list, f, ensure_ascii=False, indent=2)

    # 导出 CSV（方便导入 Gephi/Neo4j 等工具）
    nodes_csv = os.path.join(output_dir, "nodes.csv")
    edges_csv = os.path.join(output_dir, "edges.csv")

    with open(nodes_csv, "w", encoding="utf-8-sig") as f:
        f.write("id,name,type,type_code,layers,degree,definition,definition_source,synonyms\n")
        for n in nodes_list:
            layers_str = "|".join(n["layers"])
            definition = n.get("definition", "").replace('"', '""').replace('\n', ' ')
            definition_source = n.get("definition_source", "")
            synonyms = "|".join(n.get("synonyms", []))
            f.write(
                f'"{n["id"]}","{n["name"]}","{n["type"]}",'
                f'"{n["type_code"]}","{layers_str}",{n["degree"]},'
                f'"{definition}","{definition_source}","{synonyms}"\n'
            )

    with open(edges_csv, "w", encoding="utf-8-sig") as f:
        f.write("id,source,target,relation,relation_code,source_article,confidence,layer,source_articles\n")
        for e in edges_list:
            source_articles = "|".join(e.get("source_articles", []))
            f.write(
                f'"{e["id"]}","{e["source"]}","{e["target"]}",'
                f'"{e["relation"]}","{e["relation_code"]}",'
                f'"{e["source_article"]}",{e["confidence"]},"{e["layer"]}","{source_articles}"\n'
            )

    # 导出 Neo4j Cypher 导入脚本
    cypher_file = export_neo4j_cypher(nodes_list, edges_list, output_dir)

    summary = {
        "nodes_count": len(nodes_list),
        "edges_count": len(edges_list),
        "node_types": dict(Counter(n["type"] for n in nodes_list)),
        "relation_types": dict(Counter(e["relation"] for e in edges_list)),
        "business_completeness": check_completeness(
            graph_to_triples(nodes_list, edges_list)
        ),
        "business_extraction": summarize_business_extraction(nodes_list, edges_list),
        "nodes_with_definition": sum(1 for n in nodes_list if n.get("definition")),
        "nodes_with_synonyms": sum(1 for n in nodes_list if n.get("synonyms")),
        "edges_with_multi_source": sum(1 for e in edges_list if e.get("source_articles")),
        "layer_nodes": len(LAYERS),
        "layer_dependencies": len(LAYER_DEPENDENCIES),
        "business_seed_nodes": sum(1 for n in nodes_list if n.get("is_seed")),
        "business_seed_edges": sum(1 for e in edges_list if e.get("is_seed")),
        "files": {
            "nodes_json": nodes_file,
            "edges_json": edges_file,
            "nodes_csv": nodes_csv,
            "edges_csv": edges_csv,
            "neo4j_cypher": cypher_file,
        },
    }

    summary_file = os.path.join(output_dir, "graph_summary.json")
    with open(summary_file, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2, default=str)

    logger.info(f"图谱已导出到: {output_dir}")
    logger.info(f"  节点: {len(nodes_list)} (含 {len(LAYERS)} 个 Layer 骨架节点)")
    logger.info(f"  边: {len(edges_list)} (含 {len(LAYER_DEPENDENCIES)} 条层间依赖边)")
    logger.info(f"  Neo4j 脚本: {cypher_file}")

    return summary


# ============================================================
# 主流程
# ============================================================

def run_merge_validate(use_glm_review: bool = True) -> dict:
    """
    运行合并验证流程

    Args:
        use_glm_review: 是否调用 GLM 进行实体审核（建议首次运行时开启）

    Returns:
        完整报告
    """
    report = {}

    # Step 1: 加载原始三元组
    logger.info("=" * 40)
    logger.info("Step 1: 加载原始三元组")
    logger.info("=" * 40)
    triples, all_results = load_raw_triples()  # 返回三元组和原始结果
    report["raw_count"] = len(triples)

    if not triples:
        logger.error("没有加载到任何三元组！请先运行 Phase 2 抽取。")
        return report

    # Step 2: 实体归一化
    logger.info("\n" + "=" * 40)
    logger.info("Step 2: 实体归一化")
    logger.info("=" * 40)
    alias_map = build_alias_map()

    if use_glm_review:
        logger.info("调用 GLM 审核实体名称...")
        try:
            glm_result = glm_review_entities(triples)
            # 将 GLM 发现的归一化规则合并到 alias_map
            for norm in glm_result.get("normalizations", []):
                canonical = norm["canonical"]
                for alias in norm.get("aliases", []):
                    if alias not in alias_map:
                        alias_map[alias] = canonical
                        logger.info(f"  新增别名: '{alias}' → '{canonical}'")

            # 保存 GLM 审核结果
            review_file = os.path.join(config.OUTPUT_DIR, "entity_review.json")
            with open(review_file, "w", encoding="utf-8") as f:
                json.dump(glm_result, f, ensure_ascii=False, indent=2)

        except Exception as e:
            logger.error(f"GLM 实体审核失败: {e}")

    triples = normalize_all_triples(triples, alias_map)

    # Step 3: 去重
    logger.info("\n" + "=" * 40)
    logger.info("Step 3: 三元组去重")
    logger.info("=" * 40)
    triples, dedup_stats = deduplicate_triples(triples)
    report["dedup_stats"] = dedup_stats

    # Step 4: 类型校验
    logger.info("\n" + "=" * 40)
    logger.info("Step 4: 类型校验")
    logger.info("=" * 40)
    type_issues = []
    for t in triples:
        issues = validate_triple_types(t)
        if issues:
            type_issues.append({
                "triple": f"{t['subject']} --{t['relation']}--> {t['object']}",
                "issues": issues,
            })

    if type_issues:
        logger.warning(f"发现 {len(type_issues)} 条类型校验问题")
        for ti in type_issues[:10]:
            logger.warning(f"  {ti['triple']}: {', '.join(ti['issues'])}")
    else:
        logger.info("所有三元组类型校验通过")

    report["type_issues"] = type_issues

    # Step 5: 完整性校验
    logger.info("\n" + "=" * 40)
    logger.info("Step 5: 完整性校验")
    logger.info("=" * 40)
    completeness = check_completeness(triples)
    report["completeness"] = completeness

    for check_name, check_result in completeness["completeness_checks"].items():
        status = "PASS" if check_result.get("pass") else "FAIL"
        logger.info(f"  [{status}] {check_name}")
        if check_result.get("missing"):
            logger.info(f"         缺失: {check_result['missing']}")

    logger.info(f"\n  总节点数: {completeness['total_nodes']}")
    logger.info(f"  总边数: {completeness['total_edges']}")

    # Step 5.5: 收集定义（属性图谱增强）
    logger.info("\n" + "=" * 40)
    logger.info("Step 5.5: 收集实体定义")
    logger.info("=" * 40)
    definitions_map = collect_definitions(all_results, alias_map)
    report["definitions_count"] = len(definitions_map)

    # Step 6: 导出
    logger.info("\n" + "=" * 40)
    logger.info("Step 6: 导出最终图谱")
    logger.info("=" * 40)
    export_summary = export_graph(triples, definitions_map=definitions_map)
    report["export"] = export_summary

    # 保存完整报告
    report_file = os.path.join(config.FINAL_DIR, "merge_report.json")
    with open(report_file, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2, default=str)

    stats = get_call_stats()
    logger.info(f"\nGLM 调用统计: {stats}")

    return report


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    import argparse

    parser = argparse.ArgumentParser(description="Phase 3: 合并与验证")
    parser.add_argument("--no-glm-review", action="store_true",
                        help="不调用 GLM 审核实体（仅用预定义别名表）")
    args = parser.parse_args()

    print("=" * 60)
    print("Phase 3: 实体归一化、去重与验证")
    print("=" * 60)

    run_merge_validate(use_glm_review=not args.no_glm_review)
