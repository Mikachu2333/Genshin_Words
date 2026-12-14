"""合并审校词表到 Rime 词库并派生 Fcitx5 词库；两份产物都生成成功后才原子替换。

超过最大词长（默认 10 字）的检查仅作用于本次新增词条，旧词库中已有词条直接跳过；
超长新增词条不会自动入库，而是集中写入指定文件（默认 .cache/over_length.txt）供手动加入。
"""

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
import shutil
import subprocess
import tempfile

from dict_io import (
    BASE_DIR,
    DEFAULT_DICTIONARY_PATH,
    DEFAULT_MAX_LENGTH,
    DEFAULT_OVER_LENGTH_PATH,
    Entry,
    collect_over_length,
    deduplicate_entries,
    read_dictionary,
    read_entry_file,
    write_dictionary,
)


@dataclass(frozen=True)
class MergeResult:
    existing_rows: int
    incoming_rows: int
    output_rows: int
    over_length_rows: int
    dictionary_path: Path
    fcitx_path: Path
    over_length_path: Path | None = None


def merge(
    dictionary: Path,
    additions: Path | Sequence[Path] | None = None,
    *,
    max_length: int | None = DEFAULT_MAX_LENGTH,
    allow_long: bool = False,
    over_length_output: Path = DEFAULT_OVER_LENGTH_PATH,
    sort_exe: Path | None = None,
    add_exe: Path | None = None,
    pinyin_rules: Path | None = None,
) -> MergeResult:
    dictionary = dictionary.resolve()
    header, existing = read_dictionary(dictionary)
    existing_words = {entry.word for entry in existing}

    addition_paths: list[Path]
    if additions is None:
        addition_paths = []
    elif isinstance(additions, Path):
        addition_paths = [additions]
    else:
        addition_paths = list(additions)

    incoming: list[Entry] = []
    for path in addition_paths:
        incoming.extend(read_entry_file(path))

    accepted_incoming: list[Entry] = []
    over_length_incoming: list[Entry] = []
    seen_over_length: set[Entry] = set()
    check_length = max_length is not None and max_length > 0 and not allow_long

    for entry in incoming:
        # 旧词库已有的词跳过词长检查，仅检查真正新增的词条
        if check_length and entry.word not in existing_words and len(entry.word) > max_length:
            if entry not in seen_over_length:
                seen_over_length.add(entry)
                over_length_incoming.append(entry)
            continue
        accepted_incoming.append(entry)

    output = deduplicate_entries([*existing, *accepted_incoming])

    sort_bin = sort_exe or (BASE_DIR / "genshin_pinyin_sort.exe")
    add_bin = add_exe or (BASE_DIR / "genshin_pinyin_add.exe")
    rules_file = pinyin_rules or (BASE_DIR / "pinyin_rules.json")
    fcitx_destination = dictionary.with_name("yuanshen_fcitx5.txt")

    with tempfile.TemporaryDirectory(prefix="merge-", dir=dictionary.parent) as directory:
        staging = Path(directory)
        staged_dictionary = staging / "yuanshen.dict.yaml"
        write_dictionary(staged_dictionary, header, output)
        shutil.copyfile(rules_file, staging / "pinyin_rules.json")
        for executable in (sort_bin, add_bin):
            subprocess.run([str(executable), str(staged_dictionary)], cwd=staging, check=True)
        staged_fcitx = staging / "yuanshen_fcitx5.txt"
        if not staged_fcitx.is_file() or not staged_fcitx.stat().st_size:
            raise ValueError("Fcitx5 生成器没有产出词库")

        # Windows 上 TemporaryDirectory 的私有 ACL 会随移动文件带出。
        # 先复制到目标父目录，使待发布文件继承工作区权限，再原子替换。
        publishing: list[tuple[Path, Path]] = []
        try:
            for staged, destination in (
                (staged_dictionary, dictionary),
                (staged_fcitx, fcitx_destination),
            ):
                temporary = destination.with_name(destination.name + ".tmp")
                shutil.copyfile(staged, temporary)
                publishing.append((temporary, destination))
            for temporary, destination in publishing:
                temporary.replace(destination)
        finally:
            for temporary, _ in publishing:
                temporary.unlink(missing_ok=True)

    written_over_length_path: Path | None = None
    if over_length_incoming:
        final_words = {entry.word for entry in output}
        total_collected = collect_over_length(
            over_length_output,
            (entry.render() for entry in over_length_incoming),
            exclude_words=final_words,
        )
        written_over_length_path = over_length_output
        print(
            f"检测到 {len(over_length_incoming)} 条新增词条超过 {max_length} 字，"
            f"已集中写入 {over_length_output}（累计 {len(total_collected)} 条待手动加入）"
        )

    print(
        f"词条行 {len(existing)}（新增入库候选 {len(accepted_incoming)}）→ {len(output)}；"
        "Rime 与 Fcitx5 词库已更新"
    )
    return MergeResult(
        existing_rows=len(existing),
        incoming_rows=len(incoming),
        output_rows=len(output),
        over_length_rows=len(over_length_incoming),
        dictionary_path=dictionary,
        fcitx_path=fcitx_destination,
        over_length_path=written_over_length_path,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dictionary",
        type=Path,
        default=DEFAULT_DICTIONARY_PATH,
        help="Rime 源词库路径（默认 yuanshen.dict.yaml）",
    )
    parser.add_argument(
        "--entries",
        type=Path,
        nargs="+",
        default=[BASE_DIR / "after_del.txt"],
        help="待合并的审校词表文件，可传多个（默认 after_del.txt）",
    )
    parser.add_argument(
        "--no-append",
        action="store_true",
        help="只校验、去重并重排现有词库，不追加外部词表",
    )
    parser.add_argument(
        "--max-length",
        type=int,
        default=DEFAULT_MAX_LENGTH,
        help=f"新增词条自动入库的最大词长，超出项集中写入超长文件（默认 {DEFAULT_MAX_LENGTH}；传 0 关闭检查）",
    )
    parser.add_argument(
        "--allow-long",
        action="store_true",
        help="放行超过最大词长的新增词条直接入库",
    )
    parser.add_argument(
        "--over-length-output",
        type=Path,
        default=DEFAULT_OVER_LENGTH_PATH,
        help="超长新增词条集中输出路径（默认 .cache/over_length.txt）",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    options = parser.parse_args(argv)
    max_length = None if options.max_length <= 0 else options.max_length
    additions = None if options.no_append else options.entries
    try:
        merge(
            options.dictionary,
            additions,
            max_length=max_length,
            allow_long=options.allow_long,
            over_length_output=options.over_length_output,
        )
    except ValueError as error:
        parser.exit(2, f"合并中止：{error}\n")


if __name__ == "__main__":
    main()
