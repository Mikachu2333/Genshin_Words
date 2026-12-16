"""词库更新入口：直接运行按顶部 4 个 commit 常量一键生成 after_del.txt；也支持独立分步执行。

默认行为（直接运行 `python update_dictionary.py`）：
- 等价于 `prepare` 子命令：按顶部常量读取 Snap.Metadata 与 animegamedata2 (Genshin_NPC_DATA)
  的旧、新提交，合并清洗并提前相对 yuanshen.dict.yaml 去重，输出到 after_del.txt。
- 不会自动执行 merge；请手工审校 after_del.txt 后再手动运行 `python merge.py`。

子命令：
- prepare          一键提取 Snap.Metadata + Genshin_NPC_DATA 并相对词库去重输出 after_del.txt（默认）
- clean            对任意单个或多个词表文件（如 final_npc.txt）执行正则清洗与去重
- extract-metadata 仅从 Snap.Metadata 两个 commit 提取增量词条
- extract-npc      仅从 Genshin_NPC_DATA 提取增量并做正则清洗与去重
- merge            将人工审校后的词表合并到正式词库，排序并生成 Fcitx5 词库
"""

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
import os
from pathlib import Path
import subprocess
import sys

from dict_io import (
    BASE_DIR,
    DEFAULT_DICTIONARY_PATH,
    DEFAULT_MAX_LENGTH,
    DEFAULT_OVER_LENGTH_PATH,
    collect_over_length,
    deduplicate_lines,
    load_dictionary_words,
    write_text_atomic,
)
import extract_words
import merge as merge_module
from replace_self import clean_text_lines

# ==============================================================================
# 一键更新配置：填入 4 个 commit id 后，直接运行 `python update_dictionary.py`
# 即可同步提取 Snap.Metadata 与 animegamedata2 (Genshin_NPC_DATA) 的增量，
# 提前相对 yuanshen.dict.yaml 及相互之间去重并写入 after_del.txt（不自动 merge）。
# 如只需提取单侧来源，可将另一侧的两个常量同时留空 ""。
# ==============================================================================
SNAP_OLD_COMMIT = "2a835bc5a438"
SNAP_NEW_COMMIT = "0487b197a2b2"
ANIME_OLD_COMMIT = "a311cd77d7da"
ANIME_NEW_COMMIT = "663f2f3ea151"


@dataclass(frozen=True)
class CleanResult:
    input_lines: int
    cleaned_lines: int
    excluded_count: int
    duplicated_count: int
    over_length_collected: int
    words: list[str]
    output_path: Path
    over_length_path: Path | None = None


@dataclass(frozen=True)
class PrepareResult:
    output_path: Path
    words: list[str]
    metadata_result: extract_words.ExtractResult | None = None
    npc_result: CleanResult | None = None
    npc_raw_path: Path | None = None


def clean_files(
    inputs: Sequence[Path],
    *,
    output_path: Path,
    mode: str = "prose",
    dictionary_path: Path | None = DEFAULT_DICTIONARY_PATH,
    exclude_files: Sequence[Path] = (),
    exclude_raw_files: Sequence[Path] = (),
    max_length: int | None = None,
    over_length_output: Path = DEFAULT_OVER_LENGTH_PATH,
) -> CleanResult:
    """对输入文件做正则清洗与保序去重，不触发其他仓库或正式词库改动。"""
    if not inputs:
        raise ValueError("至少需要提供一个输入文件")

    raw_lines: list[str] = []
    for path in inputs:
        if not path.is_file():
            raise ValueError(f"找不到输入文件：{path}")
        raw_lines.extend(
            line.strip()
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )

    cleaned: list[str] = []
    for line in raw_lines:
        cleaned.extend(clean_text_lines(line, mode=mode))

    dict_words: set[str] = set()
    exclude_set: set[str] = set()
    if dictionary_path is not None:
        if dictionary_path.exists():
            dict_words = load_dictionary_words(dictionary_path)
            exclude_set.update(dict_words)
        else:
            print(f"找不到 {dictionary_path}，跳过已收录词条过滤")

    for ref_path in exclude_files:
        if not ref_path.is_file():
            raise ValueError(f"找不到排除参考文件：{ref_path}")
        for line in ref_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                exclude_set.update(clean_text_lines(line.strip(), mode=mode))

    for raw_path in exclude_raw_files:
        if not raw_path.is_file():
            raise ValueError(f"找不到原始排除文件：{raw_path}")
        for line in raw_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped:
                exclude_set.add(stripped)

    deduped, excluded_count, duplicated_count = deduplicate_lines(cleaned, exclude=exclude_set)

    over_length_words: list[str] = []
    written_over_length_path: Path | None = None
    if max_length is not None and max_length > 0:
        kept: list[str] = []
        for word in deduped:
            if len(word) > max_length:
                over_length_words.append(word)
            else:
                kept.append(word)
        deduped = kept
        if over_length_words:
            collect_over_length(over_length_output, over_length_words, exclude_words=dict_words)
            written_over_length_path = over_length_output

    write_text_atomic(output_path, "".join(word + "\n" for word in deduped))

    remaining_over_10 = sum(1 for word in deduped if len(word) > DEFAULT_MAX_LENGTH)
    summary = (
        f"输入 {len(raw_lines)} 行 → 正则切出 {len(cleaned)} 行 → "
        f"排除已有 {excluded_count} 条，去重 {duplicated_count} 条"
    )
    if over_length_words:
        summary += f"，分流超长 {len(over_length_words)} 条至 {over_length_output}"
    summary += f" → 输出 {len(deduped)} 条（其中 >{DEFAULT_MAX_LENGTH} 字 {remaining_over_10} 条）：{output_path}"
    print(summary)

    return CleanResult(
        input_lines=len(raw_lines),
        cleaned_lines=len(cleaned),
        excluded_count=excluded_count,
        duplicated_count=duplicated_count,
        over_length_collected=len(over_length_words),
        words=deduped,
        output_path=output_path,
        over_length_path=written_over_length_path,
    )


def default_clean_output(input_path: Path) -> Path:
    suffix = input_path.suffix or ".txt"
    return input_path.with_name(f"{input_path.stem}.cleaned{suffix}")


def _build_npc_file(
    before_rev: str,
    after_rev: str,
    *,
    npc_project: Path,
    npc_repo: Path,
    work_dir: Path,
) -> Path:
    build_script = npc_project / "build.py"
    if not build_script.is_file():
        raise ValueError(f"找不到 NPC 提取脚本：{build_script}")
    work_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            sys.executable,
            str(build_script),
            before_rev,
            after_rev,
            "--repo",
            str(npc_repo),
            "--output",
            str(work_dir),
        ],
        check=True,
    )
    output_file = work_dir / "final_npc.txt"
    if not output_file.is_file():
        raise ValueError(f"NPC 提取脚本未生成预期文件：{output_file}")
    return output_file


def run_npc_extract(
    before_rev: str | None,
    after_rev: str | None,
    *,
    npc_project: Path,
    npc_repo: Path,
    work_dir: Path,
    output_path: Path,
    from_file: Path | None = None,
    mode: str = "prose",
    dictionary_path: Path | None = DEFAULT_DICTIONARY_PATH,
    max_length: int | None = None,
    over_length_output: Path = DEFAULT_OVER_LENGTH_PATH,
) -> CleanResult:
    if from_file is not None:
        source_file = from_file
    else:
        if not before_rev or not after_rev:
            raise ValueError("需要提供 GenshinData 的旧、新两个 commit，或使用 --from-file 指定现有文件")
        source_file = _build_npc_file(
            before_rev,
            after_rev,
            npc_project=npc_project,
            npc_repo=npc_repo,
            work_dir=work_dir,
        )
    return clean_files(
        [source_file],
        output_path=output_path,
        mode=mode,
        dictionary_path=dictionary_path,
        max_length=max_length,
        over_length_output=over_length_output,
    )


def prepare_candidates(
    *,
    snap_old: str | None = None,
    snap_new: str | None = None,
    anime_old: str | None = None,
    anime_new: str | None = None,
    metadata_repo: Path | None = None,
    npc_project: Path = BASE_DIR.parent / "Genshin_NPC_DATA",
    npc_repo: Path = BASE_DIR.parent / "animegamedata2",
    work_dir: Path = BASE_DIR / ".cache" / "npc",
    dictionary_path: Path | None = DEFAULT_DICTIONARY_PATH,
    output_path: Path = extract_words.DEFAULT_OUTPUT_PATH,
    snapshot_root: Path = extract_words.DEFAULT_SNAPSHOT_ROOT,
    raw_text_path: Path | None = extract_words.DEFAULT_RAW_TEXT_PATH,
    rebuild: bool = False,
    include_prose: bool = True,
    split_kinds: bool = False,
) -> PrepareResult:
    """一键提取 Snap.Metadata 与 Genshin_NPC_DATA 增量，相对词库去重并写入候选文件。"""
    resolved_snap_old = (SNAP_OLD_COMMIT if snap_old is None else snap_old).strip()
    resolved_snap_new = (SNAP_NEW_COMMIT if snap_new is None else snap_new).strip()
    resolved_anime_old = (ANIME_OLD_COMMIT if anime_old is None else anime_old).strip()
    resolved_anime_new = (ANIME_NEW_COMMIT if anime_new is None else anime_new).strip()

    has_snap = bool(resolved_snap_old or resolved_snap_new)
    if has_snap and not (resolved_snap_old and resolved_snap_new):
        raise ValueError("Snap.Metadata 需要同时填写旧、新两个 commit id（或同时留空以跳过）")

    has_anime = bool(resolved_anime_old or resolved_anime_new)
    if has_anime and not (resolved_anime_old and resolved_anime_new):
        raise ValueError("animegamedata2 (GenshinData) 需要同时填写旧、新两个 commit id（或同时留空以跳过）")

    if not has_snap and not has_anime:
        raise ValueError(
            "请至少填写一组 commit id（update_dictionary.py 顶部的 SNAP_* 或 ANIME_* 常量）"
        )

    resolved_metadata = metadata_repo or Path(
        os.environ.get("SNAP_METADATA_PATH", extract_words.DEFAULT_METADATA_PATH)
    )

    if has_snap:
        npc_raw_path: Path | None = None
        manual_sources: tuple[Path, ...] = ()
        if has_anime:
            npc_raw_path = _build_npc_file(
                resolved_anime_old,
                resolved_anime_new,
                npc_project=npc_project,
                npc_repo=npc_repo,
                work_dir=work_dir,
            )
            manual_sources = (npc_raw_path,)

        meta_result = extract_words.extract_metadata(
            resolved_snap_old,
            resolved_snap_new,
            metadata_repo=resolved_metadata,
            dictionary_path=dictionary_path,
            output_path=output_path,
            snapshot_root=snapshot_root,
            raw_text_path=raw_text_path,
            rebuild=rebuild,
            include_prose=include_prose,
            split_kinds=split_kinds,
            manual_sources=manual_sources,
        )
        print(f"人工审校 {meta_result.output_path} 后，请手动运行：python merge.py")
        return PrepareResult(
            output_path=meta_result.output_path,
            words=meta_result.words,
            metadata_result=meta_result,
            npc_raw_path=npc_raw_path,
        )

    npc_result = run_npc_extract(
        resolved_anime_old,
        resolved_anime_new,
        npc_project=npc_project,
        npc_repo=npc_repo,
        work_dir=work_dir,
        output_path=output_path,
        dictionary_path=dictionary_path,
    )
    print(f"人工审校 {npc_result.output_path} 后，请手动运行：python merge.py")
    return PrepareResult(
        output_path=npc_result.output_path,
        words=npc_result.words,
        npc_result=npc_result,
        npc_raw_path=work_dir / "final_npc.txt",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # 0. prepare：默认一键提取 Snap.Metadata + Genshin_NPC_DATA -> after_del.txt
    prepare_parser = subparsers.add_parser(
        "prepare",
        help="一键提取 Snap.Metadata 与 Genshin_NPC_DATA 增量并相对词库去重输出 after_del.txt（直接运行默认执行）",
    )
    prepare_parser.add_argument(
        "--snap-old",
        default=None,
        help="覆盖顶部常量 SNAP_OLD_COMMIT（传空字符串可跳过 Snap.Metadata）",
    )
    prepare_parser.add_argument(
        "--snap-new",
        default=None,
        help="覆盖顶部常量 SNAP_NEW_COMMIT（传空字符串可跳过 Snap.Metadata）",
    )
    prepare_parser.add_argument(
        "--anime-old",
        default=None,
        help="覆盖顶部常量 ANIME_OLD_COMMIT（传空字符串可跳过 Genshin_NPC_DATA）",
    )
    prepare_parser.add_argument(
        "--anime-new",
        default=None,
        help="覆盖顶部常量 ANIME_NEW_COMMIT（传空字符串可跳过 Genshin_NPC_DATA）",
    )
    prepare_parser.add_argument(
        "--metadata",
        type=Path,
        default=Path(os.environ.get("SNAP_METADATA_PATH", extract_words.DEFAULT_METADATA_PATH)),
        help="Snap.Metadata 本地仓库路径（默认 ../Snap.Metadata）",
    )
    prepare_parser.add_argument(
        "--npc-project",
        type=Path,
        default=BASE_DIR.parent / "Genshin_NPC_DATA",
        help="Genshin_NPC_DATA 仓库路径（默认 ../Genshin_NPC_DATA）",
    )
    prepare_parser.add_argument(
        "--npc-repo",
        type=Path,
        default=BASE_DIR.parent / "animegamedata2",
        help="GenshinData 仓库路径（默认 ../animegamedata2）",
    )
    prepare_parser.add_argument(
        "--work-dir",
        type=Path,
        default=BASE_DIR / ".cache" / "npc",
        help="build.py 中间输出目录（默认 .cache/npc）",
    )
    prepare_parser.add_argument(
        "--dictionary",
        type=Path,
        default=DEFAULT_DICTIONARY_PATH,
        help="用于去重的现有词库（默认 yuanshen.dict.yaml）",
    )
    prepare_parser.add_argument(
        "--no-dict-filter",
        action="store_true",
        help="不过滤 yuanshen.dict.yaml 中已收录的词条",
    )
    prepare_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=extract_words.DEFAULT_OUTPUT_PATH,
        help="候选词表输出路径（默认 after_del.txt）",
    )
    prepare_parser.add_argument(
        "--raw-output",
        type=Path,
        default=extract_words.DEFAULT_RAW_TEXT_PATH,
        help="原始新增文本 JSONL 路径（默认 .cache/new_texts.jsonl）",
    )
    prepare_parser.add_argument(
        "--snapshots",
        type=Path,
        default=extract_words.DEFAULT_SNAPSHOT_ROOT,
        help="快照缓存目录（默认 .snapshots）",
    )
    prepare_parser.add_argument("--rebuild", action="store_true", help="重新解包快照")
    prepare_parser.add_argument(
        "--names-only",
        action="store_true",
        help="Snap.Metadata 只提取命名字段，跳过剧情对话与长描述正文",
    )
    prepare_parser.add_argument(
        "--split-kinds",
        action="store_true",
        help="额外输出 <输出名>.names.txt 与 <输出名>.prose.txt 便于分类审校",
    )

    # 1. clean：单文件/多文件正则清洗 + 去重
    clean_parser = subparsers.add_parser(
        "clean",
        help="单独对某个或多个词表文件（如 final_npc.txt）做正则清洗与去重",
    )
    clean_parser.add_argument(
        "inputs",
        type=Path,
        nargs="+",
        help="待清洗的文本文件（例如 final_npc.txt）",
    )
    clean_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="输出路径（默认 <首个输入文件名>.cleaned.txt）",
    )
    clean_parser.add_argument(
        "-i",
        "--in-place",
        action="store_true",
        help="原地写回输入文件（仅支持单个输入文件）",
    )
    clean_parser.add_argument(
        "--mode",
        choices=("prose", "name"),
        default="prose",
        help="清洗模式：prose 走完整 replace_self 正则链（默认）；name 仅去标记与引号保留整名",
    )
    clean_parser.add_argument(
        "--dictionary",
        type=Path,
        default=DEFAULT_DICTIONARY_PATH,
        help="用于去重的现有词库（默认 yuanshen.dict.yaml）",
    )
    clean_parser.add_argument(
        "--no-dict-filter",
        action="store_true",
        help="不过滤 yuanshen.dict.yaml 里已收录的词条，只做正则清洗与文件内去重",
    )
    clean_parser.add_argument(
        "--exclude",
        type=Path,
        action="append",
        default=[],
        help="排除参考文件（按相同清洗模式切分后排除对应词条，可多次指定）",
    )
    clean_parser.add_argument(
        "--exclude-raw",
        type=Path,
        action="append",
        default=[],
        help="按原文整行排除的词表文件（可多次指定）",
    )
    clean_parser.add_argument(
        "--max-length",
        type=int,
        default=None,
        help="可选：将超过指定字数的新增词条分流到超长文件（默认不分流，仅统计提示）",
    )
    clean_parser.add_argument(
        "--over-length-output",
        type=Path,
        default=DEFAULT_OVER_LENGTH_PATH,
        help="超长词条集中输出路径（默认 .cache/over_length.txt）",
    )

    # 2. extract-metadata：仅提取 Snap.Metadata 增量
    meta_parser = subparsers.add_parser(
        "extract-metadata",
        help="仅从 Snap.Metadata 两个 commit 提取增量词条，不涉及 NPC 或正式词库",
    )
    meta_parser.add_argument(
        "revs",
        nargs="*",
        metavar="REV",
        help="旧、新两个 commit id；省略时读取 ReadMe.md 中的 git diff 区间",
    )
    meta_parser.add_argument(
        "--metadata",
        type=Path,
        default=Path(os.environ.get("SNAP_METADATA_PATH", extract_words.DEFAULT_METADATA_PATH)),
        help="Snap.Metadata 本地仓库路径（默认 ../Snap.Metadata）",
    )
    meta_parser.add_argument(
        "--dictionary",
        type=Path,
        default=DEFAULT_DICTIONARY_PATH,
        help="用于去重的现有词库（默认 yuanshen.dict.yaml）",
    )
    meta_parser.add_argument(
        "--no-dict-filter",
        action="store_true",
        help="不过滤 yuanshen.dict.yaml 中已收录的词条",
    )
    meta_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=extract_words.DEFAULT_OUTPUT_PATH,
        help="候选词表输出路径（默认 after_del.txt）",
    )
    meta_parser.add_argument(
        "--raw-output",
        type=Path,
        default=extract_words.DEFAULT_RAW_TEXT_PATH,
        help="原始新增文本 JSONL 路径（默认 .cache/new_texts.jsonl）",
    )
    meta_parser.add_argument(
        "--snapshots",
        type=Path,
        default=extract_words.DEFAULT_SNAPSHOT_ROOT,
        help="快照缓存目录（默认 .snapshots）",
    )
    meta_parser.add_argument("--rebuild", action="store_true", help="重新解包快照")
    meta_parser.add_argument(
        "--names-only",
        action="store_true",
        help="只提取命名字段，跳过剧情对话与长描述正文",
    )
    meta_parser.add_argument(
        "--split-kinds",
        action="store_true",
        help="额外输出 <输出名>.names.txt 与 <输出名>.prose.txt 便于分类审校",
    )

    # 3. extract-npc：仅提取并清洗 NPC 数据
    npc_parser = subparsers.add_parser(
        "extract-npc",
        help="仅从 Genshin_NPC_DATA 提取并执行正则清洗与去重，不涉及 Snap.Metadata",
    )
    npc_parser.add_argument(
        "revs",
        nargs="*",
        metavar="REV",
        help="GenshinData 的旧、新两个 commit id（使用 --from-file 时可省略）",
    )
    npc_parser.add_argument(
        "--from-file",
        type=Path,
        help="直接清洗已有的 NPC 文件（如 final_npc.txt），跳过调用 build.py",
    )
    npc_parser.add_argument(
        "--npc-project",
        type=Path,
        default=BASE_DIR.parent / "Genshin_NPC_DATA",
        help="Genshin_NPC_DATA 仓库路径（默认 ../Genshin_NPC_DATA）",
    )
    npc_parser.add_argument(
        "--npc-repo",
        type=Path,
        default=BASE_DIR.parent / "animegamedata2",
        help="GenshinData 仓库路径（默认 ../animegamedata2）",
    )
    npc_parser.add_argument(
        "--work-dir",
        type=Path,
        default=BASE_DIR / ".cache" / "npc",
        help="build.py 中间输出目录（默认 .cache/npc）",
    )
    npc_parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=BASE_DIR / ".cache" / "npc_cleaned.txt",
        help="清洗后的 NPC 候选词表输出路径（默认 .cache/npc_cleaned.txt）",
    )
    npc_parser.add_argument(
        "--mode",
        choices=("prose", "name"),
        default="prose",
        help="清洗模式（默认 prose）",
    )
    npc_parser.add_argument(
        "--dictionary",
        type=Path,
        default=DEFAULT_DICTIONARY_PATH,
        help="用于去重的现有词库（默认 yuanshen.dict.yaml）",
    )
    npc_parser.add_argument(
        "--no-dict-filter",
        action="store_true",
        help="不过滤 yuanshen.dict.yaml 中已收录的词条",
    )
    npc_parser.add_argument(
        "--max-length",
        type=int,
        default=None,
        help="可选：将超过指定字数的新增词条分流到超长文件",
    )
    npc_parser.add_argument(
        "--over-length-output",
        type=Path,
        default=DEFAULT_OVER_LENGTH_PATH,
        help="超长词条集中输出路径（默认 .cache/over_length.txt）",
    )

    # 4. merge：合并审校结果并更新 Rime + Fcitx5 词库
    merge_parser = subparsers.add_parser(
        "merge",
        help="合并人工审校后的词表到 yuanshen.dict.yaml，排序并生成 Fcitx5 词库",
    )
    merge_parser.add_argument(
        "entries",
        type=Path,
        nargs="*",
        help="待合并的词表文件（可传多个；省略时默认 after_del.txt，除非指定 --no-append）",
    )
    merge_parser.add_argument(
        "--dictionary",
        type=Path,
        default=DEFAULT_DICTIONARY_PATH,
        help="Rime 源词库路径（默认 yuanshen.dict.yaml）",
    )
    merge_parser.add_argument(
        "--no-append",
        action="store_true",
        help="只校验、去重并重排现有词库，不追加外部词表",
    )
    merge_parser.add_argument(
        "--max-length",
        type=int,
        default=DEFAULT_MAX_LENGTH,
        help=f"新增词条自动入库的最大词长，超出项集中写入超长文件（默认 {DEFAULT_MAX_LENGTH}；传 0 关闭检查）",
    )
    merge_parser.add_argument(
        "--allow-long",
        action="store_true",
        help="放行超过最大词长的新增词条直接入库",
    )
    merge_parser.add_argument(
        "--over-length-output",
        type=Path,
        default=DEFAULT_OVER_LENGTH_PATH,
        help="超长新增词条集中输出路径（默认 .cache/over_length.txt）",
    )

    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    effective_argv = list(sys.argv[1:] if argv is None else argv)
    if not effective_argv or (
        effective_argv[0].startswith("-") and effective_argv[0] not in ("-h", "--help")
    ):
        effective_argv = ["prepare", *effective_argv]
    options = parser.parse_args(effective_argv)

    try:
        if options.command == "prepare":
            prepare_candidates(
                snap_old=options.snap_old,
                snap_new=options.snap_new,
                anime_old=options.anime_old,
                anime_new=options.anime_new,
                metadata_repo=options.metadata,
                npc_project=options.npc_project,
                npc_repo=options.npc_repo,
                work_dir=options.work_dir,
                dictionary_path=None if options.no_dict_filter else options.dictionary,
                output_path=options.output,
                snapshot_root=options.snapshots,
                raw_text_path=options.raw_output,
                rebuild=options.rebuild,
                include_prose=not options.names_only,
                split_kinds=options.split_kinds,
            )
            return

        if options.command == "clean":
            if options.in_place and options.output is not None:
                parser.error("--in-place 与 --output 不能同时使用")
            if options.in_place:
                if len(options.inputs) != 1:
                    parser.error("--in-place 只能用于单个输入文件")
                output_path = options.inputs[0]
            else:
                output_path = options.output or default_clean_output(options.inputs[0])
            clean_files(
                options.inputs,
                output_path=output_path,
                mode=options.mode,
                dictionary_path=None if options.no_dict_filter else options.dictionary,
                exclude_files=options.exclude,
                exclude_raw_files=options.exclude_raw,
                max_length=options.max_length,
                over_length_output=options.over_length_output,
            )
            return

        if options.command == "extract-metadata":
            if len(options.revs) == 2:
                old_rev, new_rev = options.revs
            elif not options.revs:
                old_rev, new_rev = extract_words.commit_range()
            else:
                parser.error("要么给两个 commit id，要么一个都不给（改为读 ReadMe.md）")
            extract_words.extract_metadata(
                old_rev,
                new_rev,
                metadata_repo=options.metadata,
                dictionary_path=None if options.no_dict_filter else options.dictionary,
                output_path=options.output,
                snapshot_root=options.snapshots,
                raw_text_path=options.raw_output,
                rebuild=options.rebuild,
                include_prose=not options.names_only,
                split_kinds=options.split_kinds,
            )
            return

        if options.command == "extract-npc":
            if options.from_file is None:
                if len(options.revs) != 2:
                    parser.error("需要提供两个 GenshinData commit，或使用 --from-file")
                before_rev, after_rev = options.revs
            else:
                before_rev = after_rev = None
            run_npc_extract(
                before_rev,
                after_rev,
                npc_project=options.npc_project,
                npc_repo=options.npc_repo,
                work_dir=options.work_dir,
                output_path=options.output,
                from_file=options.from_file,
                mode=options.mode,
                dictionary_path=None if options.no_dict_filter else options.dictionary,
                max_length=options.max_length,
                over_length_output=options.over_length_output,
            )
            return

        if options.command == "merge":
            max_length = None if options.max_length <= 0 else options.max_length
            if options.no_append:
                additions = None
            else:
                additions = options.entries or [BASE_DIR / "after_del.txt"]
            merge_module.merge(
                options.dictionary,
                additions,
                max_length=max_length,
                allow_long=options.allow_long,
                over_length_output=options.over_length_output,
            )
            return
    except ValueError as error:
        parser.exit(2, f"错误：{error}\n")


if __name__ == "__main__":
    main()
