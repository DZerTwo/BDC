"""
Phase 0: 噪音清洗

清理 MD 文件中网页爬取残留的噪音内容：
- 相关文档/相关链接
- 快速入口/导航
- ICP备案号
- 主办/承办单位信息
- 破碎图片引用
- HTML details 标签
"""
import os
import re
import glob
import logging
from config import PROJECT_ROOT, LAYER_DIRS, L4_STAGE_DIR

logger = logging.getLogger(__name__)

# ============================================================
# 噪音模式定义
# ============================================================
# 从某个标记开始到文件末尾全部是噪音
TAIL_NOISE_MARKERS = [
    r"^## 相关文档\s*$",
    r"^## 快速入口\s*$",
    r"^## 相关链接\s*$",
    r"^## 推荐阅读\s*$",
    r"^---\s*$",  # 分隔线后面通常是噪音（仅当后面紧跟导航类内容时）
    r"^国家林业和草原局\s*$",
    r"^国务院各部委\s*$",
    r"^派出机构\s*$",
    r"^直属单位\s*$",
    r"^网站地图\s*$",
]

# 行级噪音模式（匹配整行删除）
LINE_NOISE_PATTERNS = [
    r"^!\[\]\(images/[a-f0-9]+\.jpg\)$",       # 破碎图片引用
    r"^<details>.*?</details>$",                  # HTML details 标签
    r"^京ICP备\d+号.*$",                          # ICP 备案
    r"^政府网站标识码.*$",                         # 政府网站标识码
    r"^主办：.*$",                                # 主办单位
    r"^承办：.*$",                                # 承办单位
    r"^建议使用.*浏览器.*$",                       # 浏览器建议
    r"^版权所有.*$",                              # 版权信息
    r"^联系地址：.*$",                            # 联系地址
    r"^联系电话：.*$",                            # 联系电话
    r"^邮政编码：.*$",                            # 邮编
    r"^技术支持：.*$",                            # 技术支持
    r"^来源：.*中国政府网.*$",                     # 来源标注
]

# ============================================================
# 已知的完全错误文件（跳过处理，需要手动重新下载或删除）
# ============================================================
# 已删除的文件不再列出，仅保留仍需处理的错误文件
KNOWN_BAD_FILENAMES = [
    "土地储备管理办法（2025）.md",                          # 内容为陵川县土地储备计划
    "土地权属争议调查处理办法（2010修正）.md",              # 内容为北京石景山用地预审
    "最高法建筑物区分所有权纠纷解释（法释2020-17号汇编）.md", # 内容为济南中院汇编（1.7MB）
    "不动产登记规则.md",                                    # 与 L4 TD/T 1095-2024 重复
]
# 注意：以下文件经审核可以保留使用
# - 做好不动产抵押权登记通知（2021）.md → 内容为浙江省自资厅文件，含抵押登记操作细节，可作 L3 参考


def is_known_bad(filepath: str) -> bool:
    """检查是否为已知内容错误的文件"""
    filename = os.path.basename(filepath)
    return filename in KNOWN_BAD_FILENAMES


def clean_tail_noise(text: str) -> str:
    """清除从某个标记开始的尾部噪音"""
    lines = text.split("\n")
    cut_idx = len(lines)

    for i in range(len(lines) - 1, -1, -1):
        line = lines[i].strip()
        for marker in TAIL_NOISE_MARKERS:
            if re.match(marker, line):
                # 检查分隔线后面是否确实是导航类内容
                if marker.startswith(r"^---"):
                    remaining = "\n".join(lines[i + 1:i + 5]).strip()
                    if any(kw in remaining for kw in ["国家", "国务院", "网站地图", "快速入口",
                                                       "相关文档", "链接", "入口"]):
                        cut_idx = i
                        break
                else:
                    cut_idx = i
                    break

    return "\n".join(lines[:cut_idx]).strip()


def clean_line_noise(text: str) -> str:
    """清除行级噪音"""
    lines = text.split("\n")
    cleaned = []
    for line in lines:
        skip = False
        for pattern in LINE_NOISE_PATTERNS:
            if re.match(pattern, line.strip()):
                skip = True
                break
        if not skip:
            cleaned.append(line)
    return "\n".join(cleaned)


def clean_md_file(filepath: str, dry_run: bool = False) -> dict:
    """
    清洗单个 MD 文件

    Returns:
        {"file": path, "original_lines": N, "cleaned_lines": M,
         "removed_lines": K, "is_bad": bool, "changes": [...]}
    """
    result = {
        "file": filepath,
        "original_lines": 0,
        "cleaned_lines": 0,
        "removed_lines": 0,
        "is_bad": False,
        "changes": [],
    }

    if is_known_bad(filepath):
        result["is_bad"] = True
        result["changes"].append("SKIP: 已知内容错误，需重新下载")
        return result

    with open(filepath, "r", encoding="utf-8") as f:
        original = f.read()

    original_lines = original.split("\n")
    result["original_lines"] = len(original_lines)

    # Step 1: 清除尾部噪音
    after_tail = clean_tail_noise(original)

    # Step 2: 清除行级噪音
    after_line = clean_line_noise(after_tail)

    # Step 3: 清除多余空行（连续3个以上空行 → 2个）
    cleaned = re.sub(r"\n{4,}", "\n\n\n", after_line)

    cleaned_lines = cleaned.split("\n")
    result["cleaned_lines"] = len(cleaned_lines)
    result["removed_lines"] = result["original_lines"] - result["cleaned_lines"]

    if result["removed_lines"] > 0:
        result["changes"].append(
            f"CLEAN: 移除了 {result['removed_lines']} 行噪音"
        )

    # 写回文件
    if not dry_run and result["removed_lines"] > 0:
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(cleaned)

    return result


def collect_all_md_files() -> list:
    """收集所有四层的 MD 文件路径"""
    files = []
    for layer, dir_path in LAYER_DIRS.items():
        if not os.path.exists(dir_path):
            logger.warning(f"目录不存在: {dir_path}")
            continue
        for f in sorted(glob.glob(os.path.join(dir_path, "*.md"))):
            files.append((layer, f))

    # L4 暂存区（仅当正式目录中没有同名文件时才添加）
    if os.path.exists(L4_STAGE_DIR):
        l4_formal_files = set()
        l4_formal_dir = LAYER_DIRS.get("L4", "")
        if os.path.exists(l4_formal_dir):
            l4_formal_files = set(
                os.path.basename(f)
                for f in glob.glob(os.path.join(l4_formal_dir, "*.md"))
            )
        for d in os.listdir(L4_STAGE_DIR):
            auto_dir = os.path.join(L4_STAGE_DIR, d, "auto")
            if os.path.isdir(auto_dir):
                for f in glob.glob(os.path.join(auto_dir, "*.md")):
                    if os.path.basename(f) not in l4_formal_files:
                        files.append(("L4", f))

    return files


def run_clean(dry_run: bool = False) -> dict:
    """
    运行全量清洗

    Args:
        dry_run: 如果为 True，只报告不修改

    Returns:
        汇总报告
    """
    files = collect_all_md_files()
    logger.info(f"共发现 {len(files)} 个 MD 文件")

    report = {
        "total_files": len(files),
        "cleaned_files": 0,
        "bad_files": [],
        "total_removed_lines": 0,
        "details": [],
    }

    for layer, filepath in files:
        filename = os.path.basename(filepath)
        result = clean_md_file(filepath, dry_run=dry_run)
        result["layer"] = layer
        result["filename"] = filename
        report["details"].append(result)

        if result["is_bad"]:
            report["bad_files"].append(f"[{layer}] {filename}")
            logger.warning(f"  [BAD] [{layer}] {filename}: 需重新下载")
        elif result["removed_lines"] > 0:
            report["cleaned_files"] += 1
            report["total_removed_lines"] += result["removed_lines"]
            logger.info(
                f"  [CLEAN] [{layer}] {filename}: "
                f"移除 {result['removed_lines']} 行"
            )
        else:
            logger.info(f"  [OK] [{layer}] {filename}: 无需清洗")

    logger.info(
        f"\n汇总: {report['total_files']} 个文件, "
        f"{report['cleaned_files']} 个已清洗, "
        f"{len(report['bad_files'])} 个需重新下载, "
        f"共移除 {report['total_removed_lines']} 行噪音"
    )

    return report


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(message)s",
    )
    import argparse

    parser = argparse.ArgumentParser(description="清洗 MD 文件噪音")
    parser.add_argument("--dry-run", action="store_true",
                        help="只报告不修改文件")
    args = parser.parse_args()

    print("=" * 60)
    print("Phase 0: MD 文件噪音清洗")
    print("=" * 60)
    if args.dry_run:
        print("【试运行模式】不会修改文件\n")

    report = run_clean(dry_run=args.dry_run)

    print("\n" + "=" * 60)
    print("需要重新下载的文件：")
    print("=" * 60)
    for f in report["bad_files"]:
        print(f"  - {f}")
