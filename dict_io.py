"""Rime 词典读写、纯汉字校验与去重公共模块。"""

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
import re

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DICTIONARY_PATH = BASE_DIR / "yuanshen.dict.yaml"
DEFAULT_OVER_LENGTH_PATH = BASE_DIR / ".cache" / "over_length.txt"
DEFAULT_MAX_LENGTH = 10

# 汉字及扩展区、兼容区，以及 々 〇 这两个汉字系符号
HAN = r"㐀-䶿一-鿿々〇豈-﫿\U00020000-\U0002ffff"
HAN_WORD = re.compile(f"^[{HAN}]+$")
HAN_RUN = re.compile(f"[{HAN}]+")


@dataclass(frozen=True)
class Entry:
    word: str
    columns: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not HAN_WORD.fullmatch(self.word):
            raise ValueError(f"不是纯汉字词条：{self.word!r}")

    def render(self) -> str:
        return "\t".join((self.word, *self.columns))


def parse_entry_line(line: str) -> Entry:
    word, *columns = line.split("\t")
    return Entry(word, tuple(columns))


def read_dictionary(path: Path) -> tuple[list[str], list[Entry]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    try:
        boundary = lines.index("...") + 1
    except ValueError as error:
        raise ValueError(f"{path} 缺少 Rime 头部结束标记 ...") from error
    header = lines[:boundary]
    entries: list[Entry] = []
    for number, line in enumerate(lines[boundary:], boundary + 1):
        if not line.strip() or line.startswith("#"):
            continue
        word, *columns = line.split("\t")
        if not HAN_WORD.fullmatch(word):
            raise ValueError(f"{path}:{number} 不是纯汉字词条：{word!r}")
        entries.append(Entry(word, tuple(columns)))
    return header, entries


def read_entry_file(path: Path) -> list[Entry]:
    entries: list[Entry] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        word, *columns = stripped.split("\t")
        if not HAN_WORD.fullmatch(word):
            raise ValueError(f"{path}:{number} 不是纯汉字词条：{word!r}")
        entries.append(Entry(word, tuple(columns)))
    return entries


def load_dictionary_words(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {entry.word for entry in read_dictionary(path)[1]}


def write_text_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content, encoding="utf-8", newline="\n")
    temporary.replace(path)


def write_dictionary(path: Path, header: list[str], entries: Iterable[Entry]) -> None:
    content = "\n".join(header) + "\n\n"
    content += "".join(entry.render() + "\n" for entry in entries)
    write_text_atomic(path, content)


def deduplicate_entries(entries: Iterable[Entry]) -> list[Entry]:
    """整行去重，保留首次出现顺序；同词若已有手工读音则忽略冗余的无注音行。"""
    raw = list(entries)
    annotated_words = {entry.word for entry in raw if entry.columns}
    output: list[Entry] = []
    seen: set[Entry] = set()
    for entry in raw:
        if not entry.columns and entry.word in annotated_words:
            continue
        if entry not in seen:
            seen.add(entry)
            output.append(entry)
    return output


def deduplicate_lines(
    lines: Iterable[str],
    *,
    exclude: set[str] | None = None,
) -> tuple[list[str], int, int]:
    """按输入顺序去重并过滤排除集合，返回 (结果列表, 被排除数, 重复数)。"""
    excluded_set = exclude or set()
    result: list[str] = []
    seen: set[str] = set()
    excluded_count = 0
    duplicated_count = 0
    for line in lines:
        if line in excluded_set:
            excluded_count += 1
        elif line in seen:
            duplicated_count += 1
        else:
            seen.add(line)
            result.append(line)
    return result, excluded_count, duplicated_count


def collect_over_length(
    path: Path,
    new_lines: Iterable[str],
    *,
    exclude_words: set[str] | None = None,
) -> list[str]:
    """将新增超长词条集中写入单个文件，保留既有未入库项并保序去重。"""
    excluded = exclude_words or set()
    combined: list[str] = []
    seen: set[str] = set()

    if path.is_file():
        for raw in path.read_text(encoding="utf-8").splitlines():
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            word = stripped.split("\t", 1)[0]
            if word in excluded or stripped in seen:
                continue
            seen.add(stripped)
            combined.append(stripped)

    for item in new_lines:
        stripped = item.strip()
        if not stripped:
            continue
        word = stripped.split("\t", 1)[0]
        if word in excluded or stripped in seen:
            continue
        seen.add(stripped)
        combined.append(stripped)

    write_text_atomic(path, "".join(line + "\n" for line in combined))
    return combined
