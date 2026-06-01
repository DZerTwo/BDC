"""
不动产登记知识图谱抽取 - 主控脚本

用法:
    # 完整流程（需先配置 ZHIPU_API_KEY）
    python main.py

    # 只运行某个阶段
    python main.py --phase 0        # 清洗噪音
    python main.py --phase 1        # 预处理分块
    python main.py --phase 2        # 知识抽取
    python main.py --phase 3        # 合并验证

    # 试运行（不调用 API）
    python main.py --dry-run

    # 只抽取某一层
    python main.py --phase 2 --layer L1
"""
import os
import sys
import json
import logging
import argparse
from datetime import datetime

# 确保可以导入同目录下的模块
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config


def setup_logging(log_file: str = None):
    """配置日志"""
    handlers = [logging.StreamHandler()]
    if log_file:
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))

    logging.basicConfig(
        level=getattr(logging, config.LOG_LEVEL, logging.INFO),
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
    )


def check_api_key() -> bool:
    """检查 API Key 是否已配置"""
    if config.ZHIPU_API_KEY:
        print(f"  API Key: 已配置 ({config.ZHIPU_API_KEY[:8]}...)")
        return True
    else:
        print("  API Key: 未配置！")
        print("  请通过以下方式之一配置：")
        print("    1. 设置环境变量: set ZHIPU_API_KEY=your_key")
        print("    2. 修改 scripts/config.py 中的 ZHIPU_API_KEY")
        return False


def check_directories():
    """检查目录结构"""
    print("\n目录检查：")
    all_ok = True
    for layer, dir_path in config.LAYER_DIRS.items():
        exists = os.path.exists(dir_path)
        status = "OK" if exists else "MISSING"
        if exists:
            md_count = len([f for f in os.listdir(dir_path) if f.endswith(".md")])
            print(f"  [{status}] {layer}: {dir_path} ({md_count} 个 MD 文件)")
        else:
            print(f"  [{status}] {layer}: {dir_path}")
            all_ok = False

    # L4 暂存区
    if os.path.exists(config.L4_STAGE_DIR):
        stage_dirs = [d for d in os.listdir(config.L4_STAGE_DIR)
                      if os.path.isdir(os.path.join(config.L4_STAGE_DIR, d))]
        print(f"  [OK] L4暂存区: {len(stage_dirs)} 个待处理")

    # 输出目录
    for d in [config.OUTPUT_DIR, config.CHUNKS_DIR, config.RAW_TRIPLES_DIR, config.FINAL_DIR]:
        os.makedirs(d, exist_ok=True)

    return all_ok


def run_phase_0(dry_run: bool = False):
    """Phase 0: 噪音清洗"""
    from clean_noise import run_clean
    print("\n" + "=" * 60)
    print("Phase 0: MD 文件噪音清洗")
    print("=" * 60)
    return run_clean(dry_run=dry_run)


def run_phase_1(dry_run: bool = False):
    """Phase 1: 预处理分块"""
    from preprocess import run_preprocess
    print("\n" + "=" * 60)
    print("Phase 1: 预处理与智能分块")
    print("=" * 60)
    return run_preprocess(dry_run=dry_run)


def run_phase_2(layer=None, dry_run: bool = False):
    """Phase 2: 知识抽取"""
    from extract import run_extraction
    print("\n" + "=" * 60)
    print("Phase 2: 分层定向知识抽取")
    print("=" * 60)
    layers = [layer] if layer else None
    return run_extraction(layers=layers, dry_run=dry_run)


def run_phase_3(no_glm_review: bool = False):
    """Phase 3: 合并验证"""
    from merge_validate import run_merge_validate
    print("\n" + "=" * 60)
    print("Phase 3: 实体归一化、去重与验证")
    print("=" * 60)
    return run_merge_validate(use_glm_review=not no_glm_review)


def main():
    parser = argparse.ArgumentParser(
        description="不动产登记领域知识图谱抽取工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python main.py --dry-run              # 试运行全流程（不调用API）
  python main.py --phase 0              # 只清洗噪音
  python main.py --phase 1 --dry-run    # 试运行预处理
  python main.py --phase 2 --layer L2   # 只抽取 L2 层
  python main.py                        # 运行全流程
        """,
    )
    parser.add_argument(
        "--phase", "-p",
        type=int,
        choices=[0, 1, 2, 3],
        help="只运行指定阶段（0=清洗, 1=预处理, 2=抽取, 3=合并）",
    )
    parser.add_argument(
        "--layer", "-l",
        choices=["L1", "L2", "L3", "L4"],
        help="Phase 2 时只处理指定层",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="试运行模式：不调用 GLM API，只检查流程",
    )
    parser.add_argument(
        "--no-glm-review",
        action="store_true",
        help="Phase 3 不调用 GLM 审核实体",
    )

    args = parser.parse_args()

    # 配置日志
    log_file = os.path.join(
        config.OUTPUT_DIR,
        f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    )
    setup_logging(log_file)
    logger = logging.getLogger(__name__)

    print("=" * 60)
    print("不动产登记领域知识图谱抽取工具")
    print("=" * 60)
    print(f"项目目录: {config.PROJECT_ROOT}")
    print(f"输出目录: {config.OUTPUT_DIR}")
    print(f"抽取模型: {config.MODEL_EXTRACTION}")
    print(f"分类模型: {config.MODEL_CLASSIFY}")
    print(f"运行模式: {'试运行' if args.dry_run else '正式运行'}")

    # 运行
    phases = [args.phase] if args.phase is not None else [0, 1, 2, 3]

    # 检查环境（Phase 0 不需要 API key）
    needs_api = any(p > 0 for p in phases)
    if not args.dry_run and needs_api:
        if not check_api_key():
            print("\n请先配置 API Key，或使用 --dry-run 试运行")
            sys.exit(1)

    check_directories()

    for phase in phases:
        if phase == 0:
            report = run_phase_0(dry_run=args.dry_run)
            bad_count = len(report.get("bad_files", []))
            if bad_count > 0 and not args.dry_run:
                print(f"\n警告: {bad_count} 个文件内容错误，建议重新下载后再继续")

        elif phase == 1:
            report = run_phase_1(dry_run=args.dry_run)
            if report["total_chunks"] == 0:
                print("\n警告: 未生成任何文本块，请检查 MD 文件")
                if phase != args.phase:
                    continue

        elif phase == 2:
            report = run_phase_2(layer=args.layer, dry_run=args.dry_run)
            if report["total_triples"] == 0 and not args.dry_run:
                print("\n警告: 未抽取到任何三元组")

        elif phase == 3:
            report = run_phase_3(no_glm_review=args.no_glm_review)
            export_summary = report.get("export", {})
            completeness = export_summary.get("business_completeness") or report.get("completeness", {})
            if completeness:
                print(f"\n最终图谱: {completeness.get('total_nodes', 0)} 节点, "
                      f"{completeness.get('total_edges', 0)} 条边")
                all_pass = completeness.get("all_checks_pass", False)
                print(f"完整性校验: {'全部通过' if all_pass else '部分未通过'}")

    print("\n" + "=" * 60)
    print("完成！")
    print("=" * 60)
    print(f"日志文件: {log_file}")

    if not args.dry_run:
        final_dir = config.FINAL_DIR
        print(f"图谱数据: {final_dir}")
        print(f"  - nodes.json / nodes.csv: 节点数据")
        print(f"  - edges.json / edges.csv: 边数据")
        print(f"  - neo4j_import.cypher: Neo4j 导入脚本")
        print(f"  - graph_summary.json: 图谱统计")


if __name__ == "__main__":
    main()
