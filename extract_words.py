"""从 Snap.Metadata 的两个 commit 快照里提取新增中文文本并走正则清洗与去重。

流程：
1. 按 commit id 把两次快照的 `Genshin/CHS` 解包到 `.snapshots/<hash>/`（可复用）
2. 用 `text_fields.py` 的字段表逐文件取值，区分命名字段（name）与正文（prose）
3. 按文本与类别计算差集，保留新增文本和首次作为名称出现的旧文本
4. 名称字段做名称规范化，正文走 `replace_self.py` 正则链，再对旧快照做行级差集
5. 去掉 `yuanshen.dict.yaml` 里已经收录的词条并保序去重
6. 输出候选词表（可选 `--names-only` 只取命名字段，或 `--split-kinds` 分文件输出）
"""

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile

from dict_io import (
    BASE_DIR,
    DEFAULT_DICTIONARY_PATH,
    deduplicate_lines,
    load_dictionary_words,
    write_text_atomic,
)
from replace_self import clean_text_lines
from text_fields import metadata_records

DEFAULT_METADATA_PATH = BASE_DIR.parent / "Snap.Metadata"
DEFAULT_SNAPSHOT_ROOT = BASE_DIR / ".snapshots"
DEFAULT_RAW_TEXT_PATH = BASE_DIR / ".cache" / "new_texts.jsonl"
DEFAULT_OUTPUT_PATH = BASE_DIR / "after_del.txt"

TEXT_SUBDIR = Path("Genshin") / "CHS"
COMMIT_RANGE_PATTERN = re.compile(r"git diff ([0-9a-f]{7,40})\.\.([0-9a-f]{7,40})")
REPORT_FILE_LIMIT = 20


@dataclass(frozen=True)
class ExtractResult:
    old_hash: str
    new_hash: str
    new_text_count: int
    words: list[str]
    name_words: list[str]
    prose_words: list[str]
    output_path: Path
    names_output_path: Path | None = None
    prose_output_path: Path | None = None


def git(metadata_repo: Path, *arguments: str) -> bytes:
    return subprocess.run(
        ["git", *arguments],
        cwd=metadata_repo,
        capture_output=True,
        check=True,
    ).stdout


def resolve_rev(metadata_repo: Path, rev: str) -> str:
    try:
        return git(metadata_repo, "rev-parse", "--verify", f"{rev}^{{commit}}").decode().strip()
    except subprocess.CalledProcessError as error:
        raise SystemExit(f"Snap.Metadata 里找不到 commit：{rev}") from error


def commit_subject(metadata_repo: Path, rev: str) -> str:
    return git(metadata_repo, "log", "-1", "--format=%s", rev).decode("utf-8").strip()


def commit_range(readme_path: Path = BASE_DIR / "ReadMe.md") -> tuple[str, str]:
    readme = readme_path.read_text(encoding="utf-8")
    match = COMMIT_RANGE_PATTERN.search(readme)
    if match is None:
        raise ValueError(
            f"{readme_path} 里找不到 `git diff <old>..<new>` 形式的 commit 区间，"
            "也可以直接在命令行给出两个 commit id"
        )
    return match.group(1), match.group(2)


def extract_snapshot(
    metadata_repo: Path,
    rev: str,
    snapshot_root: Path = DEFAULT_SNAPSHOT_ROOT,
    *,
    rebuild: bool = False,
) -> tuple[str, Path]:
    """把 commit 下的 CHS 快照解包到 `<snapshot_root>/<完整 hash>/`，返回 hash 与目录。"""
    resolved = resolve_rev(metadata_repo, rev)
    destination = snapshot_root / resolved
    content = destination / TEXT_SUBDIR
    if rebuild and destination.exists():
        shutil.rmtree(destination)
    if not content.is_dir():
        destination.mkdir(parents=True, exist_ok=True)
        archive = git(metadata_repo, "archive", "--format=tar", resolved, "--", TEXT_SUBDIR.as_posix())
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(destination, filter="data")
    if not content.is_dir():
        raise FileNotFoundError(f"{resolved} 里没有 {TEXT_SUBDIR}，快照解包失败")
    return resolved, destination


def new_text_groups(
    old_snapshot: Path,
    new_snapshot: Path,
    *,
    include_prose: bool = True,
) -> list[tuple[str, list[dict[str, str]]]]:
    """新快照里出现、旧快照里没有的文本，按文件分组并保持 JSON 中的顺序。"""
    known = {
        (text, kind)
        for text, kind, _ in metadata_records(old_snapshot)
        if include_prose or kind == "name"
    }
    grouped: dict[str, list[dict[str, str]]] = {}
    reported: set[tuple[str, str]] = set()
    for text, kind, source in metadata_records(new_snapshot):
        if not include_prose and kind != "name":
            continue
        key = (text, kind)
        if key in known or key in reported:
            continue
        reported.add(key)
        grouped.setdefault(source.split(":", 1)[0], []).append(
            {"text": text, "kind": kind, "source": source}
        )
    return list(grouped.items())


def entry_lines(text: str, kind: str = "prose") -> list[str]:
    """把一段字段文本按类别清洗并切成纯汉字词条行。"""
    mode = "name" if kind == "name" else "prose"
    return clean_text_lines(text, mode=mode)


def snapshot_entry_lines(snapshot: Path, *, include_prose: bool = True) -> set[str]:
    """旧快照能切出来的全部词条行，用于行级差集过滤。"""
    lines: set[str] = set()
    for text, kind, _ in metadata_records(snapshot):
        if not include_prose and kind != "name":
            continue
        lines.update(entry_lines(text, kind))
    return lines


def report_groups(groups: list[tuple[str, list[dict[str, str]]]]) -> None:
    total = sum(len(values) for _, values in groups)
    print(f"新增文本 {total} 条，来自 {len(groups)} 个文件")
    for relative, values in groups[:REPORT_FILE_LIMIT]:
        print(f"  {relative}: {len(values)} 条")
    if len(groups) > REPORT_FILE_LIMIT:
        print(f"  …… 另有 {len(groups) - REPORT_FILE_LIMIT} 个文件")


def _kind_output_path(base_output: Path, suffix_label: str) -> Path:
    return base_output.with_name(f"{base_output.stem}.{suffix_label}{base_output.suffix}")


def extract_metadata(
    old_rev: str,
    new_rev: str,
    *,
    metadata_repo: Path = DEFAULT_METADATA_PATH,
    dictionary_path: Path | None = DEFAULT_DICTIONARY_PATH,
    output_path: Path = DEFAULT_OUTPUT_PATH,
    snapshot_root: Path = DEFAULT_SNAPSHOT_ROOT,
    raw_text_path: Path | None = DEFAULT_RAW_TEXT_PATH,
    rebuild: bool = False,
    include_prose: bool = True,
    split_kinds: bool = False,
    manual_sources: Sequence[Path] = (),
) -> ExtractResult:
    if not (metadata_repo / ".git").exists():
        raise ValueError(f"{metadata_repo} 不是 Snap.Metadata 的 git 克隆")

    old_hash, old_snapshot = extract_snapshot(metadata_repo, old_rev, snapshot_root, rebuild=rebuild)
    new_hash, new_snapshot = extract_snapshot(metadata_repo, new_rev, snapshot_root, rebuild=rebuild)
    print(f"旧快照 {old_rev} -> {old_hash[:12]}（{commit_subject(metadata_repo, old_hash)}）")
    print(f"新快照 {new_rev} -> {new_hash[:12]}（{commit_subject(metadata_repo, new_hash)}）")
    print(f"快照目录: {snapshot_root}")

    groups = new_text_groups(old_snapshot, new_snapshot, include_prose=include_prose)
    report_groups(groups)
    values = [value for _, texts in groups for value in texts]

    if raw_text_path is not None:
        raw_content = "".join(json.dumps(value, ensure_ascii=False) + "\n" for value in values)
        write_text_atomic(raw_text_path, raw_content)
        print(f"原始新增文本已写入 {raw_text_path}，调整正则后可直接对照")

    old_lines = snapshot_entry_lines(old_snapshot, include_prose=include_prose)
    known_entries: set[str] = set()
    if dictionary_path is not None:
        if dictionary_path.exists():
            known_entries = load_dictionary_words(dictionary_path)
        else:
            print(f"找不到 {dictionary_path}，跳过已收录词条过滤")
    print(f"旧快照能切出词条行 {len(old_lines)} 条，词典已收录 {len(known_entries)} 条")

    words: list[str] = []
    name_words: list[str] = []
    prose_words: list[str] = []
    seen: set[str] = set()
    seen_names: set[str] = set()
    seen_prose: set[str] = set()
    stale = indexed = duplicated = 0

    for value in values:
        kind = value["kind"]
        for line in entry_lines(value["text"], kind):
            if line in old_lines:
                stale += 1
            elif line in known_entries:
                indexed += 1
            elif line in seen:
                duplicated += 1
            else:
                seen.add(line)
                words.append(line)
                if kind == "name":
                    if line not in seen_names:
                        seen_names.add(line)
                        name_words.append(line)
                elif line not in seen_prose:
                    seen_prose.add(line)
                    prose_words.append(line)

    print(f"按行过滤：旧版本已有 {stale} 条，词典已收录 {indexed} 条，重复 {duplicated} 条")

    # 若显式指定了手工词源，则走正文清洗链追加（不参与旧快照差集，仅跳过词典已有和重复）
    if manual_sources:
        manual_raw_lines: list[str] = []
        for source in manual_sources:
            manual_raw_lines.extend(
                line.strip()
                for line in source.read_text(encoding="utf-8").splitlines()
                if line.strip()
            )
        cleaned_manual = [
            entry
            for text in manual_raw_lines
            for entry in entry_lines(text, "prose")
        ]
        manual_added, manual_excluded, manual_duplicated = deduplicate_lines(
            cleaned_manual,
            exclude=known_entries | seen,
        )
        words.extend(manual_added)
        seen.update(manual_added)
        source_labels = ", ".join(str(source) for source in manual_sources)
        print(
            f"附加手工词源补充 {len(manual_added)} 条"
            f"（排除已有 {manual_excluded} 条，去重 {manual_duplicated} 条；{source_labels}）"
        )

    content = "".join(word + "\n" for word in words)
    write_text_atomic(output_path, content)
    over_limit = sum(1 for word in words if len(word) > 10)
    print(f"去重后词条: {len(words)} 条（其中超过 10 字 {over_limit} 条），已写入 {output_path}")

    names_output_path: Path | None = None
    prose_output_path: Path | None = None
    if split_kinds:
        names_output_path = _kind_output_path(output_path, "names")
        prose_output_path = _kind_output_path(output_path, "prose")
        write_text_atomic(names_output_path, "".join(w + "\n" for w in name_words))
        write_text_atomic(prose_output_path, "".join(w + "\n" for w in prose_words))
        print(
            f"分类输出：名称 {len(name_words)} 条 -> {names_output_path}；"
            f"正文 {len(prose_words)} 条 -> {prose_output_path}"
        )

    return ExtractResult(
        old_hash=old_hash,
        new_hash=new_hash,
        new_text_count=len(values),
        words=words,
        name_words=name_words,
        prose_words=prose_words,
        output_path=output_path,
        names_output_path=names_output_path,
        prose_output_path=prose_output_path,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="按两个 commit 的 Snap.Metadata 快照提取新增词条（不依赖 NPC 数据）"
    )
    parser.add_argument(
        "revs",
        nargs="*",
        metavar="REV",
        help="旧、新两个 commit id；省略时读 ReadMe.md 里的 `git diff <old>..<new>`",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="删掉缓存，重新解包两次快照",
    )
    parser.add_argument(
        "--metadata",
        type=Path,
        default=Path(os.environ.get("SNAP_METADATA_PATH", DEFAULT_METADATA_PATH)),
        help="Snap.Metadata 克隆的位置，默认取 SNAP_METADATA_PATH 或 ../Snap.Metadata",
    )
    parser.add_argument(
        "--dictionary",
        type=Path,
        default=DEFAULT_DICTIONARY_PATH,
        help="用于去重的现有词库路径（默认 yuanshen.dict.yaml）",
    )
    parser.add_argument(
        "--no-dict-filter",
        action="store_true",
        help="不过滤 yuanshen.dict.yaml 中已收录的词条",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="候选词表输出路径（默认 after_del.txt）",
    )
    parser.add_argument(
        "--raw-output",
        type=Path,
        default=DEFAULT_RAW_TEXT_PATH,
        help="原始新增文本 JSONL 输出路径（默认 .cache/new_texts.jsonl）",
    )
    parser.add_argument(
        "--snapshots",
        type=Path,
        default=DEFAULT_SNAPSHOT_ROOT,
        help="快照解包缓存目录（默认 .snapshots）",
    )
    parser.add_argument(
        "--names-only",
        action="store_true",
        help="只提取命名字段（角色、技能、武器、物品、成就标题、家具名等），跳过剧情与描述正文",
    )
    parser.add_argument(
        "--split-kinds",
        action="store_true",
        help="额外按类别分别输出 <输出名>.names.txt 与 <输出名>.prose.txt",
    )
    parser.add_argument(
        "--manual",
        type=Path,
        action="append",
        default=[],
        help="可选：额外追加的手工词源文件（可多次指定）",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    arguments = parser.parse_args(argv)
    if len(arguments.revs) == 2:
        old_rev, new_rev = arguments.revs
    elif not arguments.revs:
        old_rev, new_rev = commit_range()
    else:
        parser.error("要么给两个 commit id，要么一个都不给（改为读 ReadMe.md）")

    try:
        extract_metadata(
            old_rev,
            new_rev,
            metadata_repo=arguments.metadata,
            dictionary_path=None if arguments.no_dict_filter else arguments.dictionary,
            output_path=arguments.output,
            snapshot_root=arguments.snapshots,
            raw_text_path=arguments.raw_output,
            rebuild=arguments.rebuild,
            include_prose=not arguments.names_only,
            split_kinds=arguments.split_kinds,
            manual_sources=arguments.manual,
        )
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
