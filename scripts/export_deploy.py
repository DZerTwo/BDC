"""
将 output/final 的图谱数据转换为 deploy/index.html 使用的 data.json。

用法:
    python scripts/export_deploy.py
"""
import json
import os
from collections import Counter
from datetime import datetime

import config


PROJECT_ROOT = config.PROJECT_ROOT
FINAL_DIR = config.FINAL_DIR
DEPLOY_DIR = os.path.join(PROJECT_ROOT, "deploy")


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def export_deploy_data():
    nodes_path = os.path.join(FINAL_DIR, "nodes.json")
    edges_path = os.path.join(FINAL_DIR, "edges.json")
    output_path = os.path.join(DEPLOY_DIR, "data.json")

    nodes = load_json(nodes_path)
    edges = load_json(edges_path)

    deploy_nodes = []
    for node in nodes:
        deploy_nodes.append({
            "id": node["id"],
            "name": node.get("name", node["id"]),
            "nodeType": node.get("type", "unknown"),
            "degree": node.get("degree", 0),
            "layers": node.get("layers", []),
            "description": node.get("description", ""),
            "definition": node.get("definition", ""),
            "definition_source": node.get("definition_source", ""),
            "definition_files": node.get("definition_files", []),
            "synonyms": node.get("synonyms", []),
            "is_seed": node.get("is_seed", False),
            "type_code": node.get("type_code", ""),
            "layer_code": node.get("layer_code", ""),
        })

    deploy_edges = []
    for edge in edges:
        deploy_edges.append({
            "source": edge["source"],
            "target": edge["target"],
            "type": edge.get("relation_code", edge.get("relation", "RELATED_TO")),
            "label": edge.get("relation", edge.get("relation_code", "")),
            "source_article": edge.get("source_article", ""),
            "source_articles": edge.get("source_articles", []),
            "source_files": edge.get("source_files", []),
            "source_file": edge.get("source_file", ""),
            "source_layers": edge.get("source_layers", []),
            "confidence": edge.get("confidence", 0),
            "layer": edge.get("layer", ""),
            "is_seed": edge.get("is_seed", False),
            "description": edge.get("description", ""),
        })

    data = {
        "nodes": deploy_nodes,
        "edges": deploy_edges,
        "meta": {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "source_nodes": nodes_path,
            "source_edges": edges_path,
            "nodes_count": len(deploy_nodes),
            "edges_count": len(deploy_edges),
            "node_types": dict(Counter(n["nodeType"] for n in deploy_nodes)),
            "edge_types": dict(Counter(e["type"] for e in deploy_edges)),
        },
    }

    os.makedirs(DEPLOY_DIR, exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))

    return data["meta"], output_path


if __name__ == "__main__":
    meta, output_path = export_deploy_data()
    print(f"已生成: {output_path}")
    print(f"节点: {meta['nodes_count']}")
    print(f"边: {meta['edges_count']}")
