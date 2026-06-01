"""
生成业务本体专用展示数据。

这条链路独立于 deploy/data.json，只输出一个小而清楚的业务本体图：
- 不展示法规文件全集
- 不展示技术标准分类大图
- 只保留业务事项、流程、材料、机构、主体、结果、规则和必要依据

用法:
    python scripts/export_business_demo.py
"""
import json
import os
from collections import defaultdict
from datetime import datetime

import config


ROOT = config.PROJECT_ROOT
FINAL_DIR = config.FINAL_DIR
DEMO_DIR = os.path.join(ROOT, "business_demo")

BUSINESS_TYPES = {
    "登记事项", "办理流程", "流程环节", "登记材料", "登记机构",
    "业务主体", "业务结果", "业务规则", "不动产客体", "法规条款",
}

BUSINESS_RELATIONS = {
    "属于", "包含事项", "包含环节", "前置环节", "必要材料",
    "办理机构", "发起", "办理", "管辖", "前置条件",
    "产生结果", "依据法规", "来源条款",
}

FOCUS_MATTERS = {
    "不动产登记", "首次登记", "变更登记", "转移登记", "注销登记",
    "更正登记", "异议登记", "预告登记", "查封登记",
}

FLOW_STEPS = {"申请", "受理", "审核", "登簿", "发证", "公告", "实地查看", "核发证书"}
MATERIALS = {"身份证明材料", "身份证明", "权属来源证明材料", "权属来源材料", "不动产登记申请书", "不动产权籍调查成果"}
AGENCIES = {"不动产登记机构", "县级不动产登记机构", "自然资源主管部门"}
ACTORS = {"申请人", "权利人", "义务人", "抵押权人", "抵押人", "代理人"}
OUTCOMES = {"不动产权证书", "不动产登记证明", "不动产登记簿记载", "不动产登记簿"}


def display_type(node):
    """把旧抽取类型归一成业务本体展示类型。"""
    name = node.get("name", node.get("id", ""))
    node_type = node.get("type", "未知")
    if name in FOCUS_MATTERS:
        return "登记事项"
    if name in FLOW_STEPS:
        return "流程环节"
    if name in MATERIALS:
        return "登记材料"
    if name in AGENCIES:
        return "登记机构"
    if name in ACTORS:
        return "业务主体"
    if name in OUTCOMES:
        return "业务结果"
    return node_type

TYPE_ORDER = {
    "登记事项": 1,
    "流程环节": 2,
    "登记材料": 3,
    "登记机构": 4,
    "业务主体": 5,
    "业务结果": 6,
    "业务规则": 7,
    "不动产客体": 8,
    "法规条款": 9,
    "办理流程": 10,
}


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def compact_node(node):
    return {
        "id": node["id"],
        "name": node.get("name", node["id"]),
        "type": display_type(node),
        "definition": node.get("definition", ""),
        "is_seed": node.get("is_seed", False),
        "degree": node.get("degree", 0),
    }


def export_business_demo():
    nodes = load_json(os.path.join(FINAL_DIR, "nodes.json"))
    edges = load_json(os.path.join(FINAL_DIR, "edges.json"))
    node_map = {n["id"]: n for n in nodes}

    selected_ids = set()
    selected_edges = []

    for edge in edges:
        rel = edge.get("relation", "")
        source = edge.get("source", "")
        target = edge.get("target", "")
        source_node = node_map.get(source, {})
        target_node = node_map.get(target, {})
        source_type = display_type(source_node)
        target_type = display_type(target_node)

        is_business_edge = (
            rel in BUSINESS_RELATIONS
            and (source_type in BUSINESS_TYPES or target_type in BUSINESS_TYPES)
        )
        is_focus = source in FOCUS_MATTERS or target in FOCUS_MATTERS

        if is_business_edge and (edge.get("is_seed") or is_focus):
            selected_edges.append({
                "source": source,
                "target": target,
                "relation": rel,
                "relation_code": edge.get("relation_code", ""),
                "source_article": edge.get("source_article", ""),
                "confidence": edge.get("confidence", 0),
            })
            selected_ids.add(source)
            selected_ids.add(target)

    # 保证核心事项一定出现，即使某些边被过滤。
    selected_ids.update(n for n in FOCUS_MATTERS if n in node_map)

    selected_nodes = [
        compact_node(node_map[node_id])
        for node_id in selected_ids
        if node_id in node_map and display_type(node_map[node_id]) in BUSINESS_TYPES
    ]
    selected_nodes.sort(key=lambda n: (TYPE_ORDER.get(n["type"], 99), n["name"]))

    node_ids = {n["id"] for n in selected_nodes}
    selected_edges = [
        e for e in selected_edges
        if e["source"] in node_ids and e["target"] in node_ids
    ]

    adjacency = defaultdict(list)
    for edge in selected_edges:
        adjacency[edge["source"]].append({
            "direction": "out",
            "relation": edge["relation"],
            "node": edge["target"],
        })
        adjacency[edge["target"]].append({
            "direction": "in",
            "relation": edge["relation"],
            "node": edge["source"],
        })

    data = {
        "meta": {
            "title": "不动产登记业务本体",
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "description": "只展示业务本体：登记事项、流程、材料、机构、主体、结果、规则。",
            "nodes_count": len(selected_nodes),
            "edges_count": len(selected_edges),
        },
        "nodes": selected_nodes,
        "edges": selected_edges,
        "adjacency": adjacency,
        "focus_matters": sorted([n for n in FOCUS_MATTERS if n in node_ids]),
    }

    os.makedirs(DEMO_DIR, exist_ok=True)
    output = os.path.join(DEMO_DIR, "business_data.json")
    with open(output, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    return output, data["meta"]


if __name__ == "__main__":
    output, meta = export_business_demo()
    print(f"已生成: {output}")
    print(f"节点: {meta['nodes_count']}")
    print(f"边: {meta['edges_count']}")
