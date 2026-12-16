import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dict_io import (
    Entry,
    deduplicate_entries,
    deduplicate_lines,
    read_dictionary,
    read_entry_file,
    write_dictionary,
)
import extract_words
import merge
from replace_self import clean_name_text, clean_prose_text, clean_text_lines
from text_fields import field_kind, field_values
import update_dictionary


class DictIoTests(unittest.TestCase):
    def test_dictionary_header_and_codes_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.dict.yaml"
            path.write_text(
                "---\nname: test\n...\n# 注释\n美露莘\tmei lu xin\t100\n",
                encoding="utf-8",
            )
            header, entries = read_dictionary(path)
            write_dictionary(path, header, entries)
            self.assertEqual(read_dictionary(path), (header, entries))

    def test_invalid_non_han_entry_is_rejected(self):
        with self.assertRaises(ValueError):
            Entry("hello")
        with self.assertRaises(ValueError):
            Entry("「温妮莎」")

    def test_extended_han_and_iteration_marks_are_accepted(self):
        self.assertEqual(Entry("々〇").word, "々〇")

    def test_deduplicate_entries_keeps_distinct_manual_readings_and_drops_redundant_plain(self):
        entries = [
            Entry("薄缘的道与光与胤", ("bao yuan de dao yu guang yu yin", "100")),
            Entry("薄缘的道与光与胤", ("bo yuan de dao yu guang yu yin", "100")),
            Entry("薄缘的道与光与胤", ("bao yuan de dao yu guang yu yin", "100")),
            Entry("薄缘的道与光与胤"),
            Entry("阿赫玛尔"),
            Entry("阿赫玛尔"),
        ]
        self.assertEqual(
            deduplicate_entries(entries),
            [
                Entry("薄缘的道与光与胤", ("bao yuan de dao yu guang yu yin", "100")),
                Entry("薄缘的道与光与胤", ("bo yuan de dao yu guang yu yin", "100")),
                Entry("阿赫玛尔"),
            ],
        )

    def test_deduplicate_lines_preserves_order_and_counts(self):
        result, excluded, duplicated = deduplicate_lines(
            ["温妮莎", "天理", "温妮莎", "阿斯莫代", "提瓦特"],
            exclude={"天理"},
        )
        self.assertEqual(result, ["温妮莎", "阿斯莫代", "提瓦特"])
        self.assertEqual(excluded, 1)
        self.assertEqual(duplicated, 1)


class ReplaceSelfTests(unittest.TestCase):
    def test_name_normalization_keeps_talent_book(self):
        self.assertEqual(clean_name_text("「慈爱」的教导"), ["慈爱的教导"])
        self.assertEqual(clean_text_lines("「慈爱」的教导", mode="name"), ["慈爱的教导"])

    def test_prose_cleaning_extracts_styled_terms_and_drops_combat_boilerplate(self):
        raw = (
            "唤春角笛攻击间隔|{param3:F1}秒\n"
            "<color=#FFD780FF>星霜的流旋</color>造成的伤害提升{PARAM#P1402201|3S1}\n"
            "「温妮莎」\n"
            "完成「森林书」世界任务\n"
            "元素战技·千早振\n"
            "12345\n"
        )
        lines = clean_prose_text(raw).splitlines()
        self.assertIn("星霜的流旋", lines)
        self.assertIn("温妮莎", lines)
        self.assertIn("森林书", lines)
        self.assertNotIn("唤春角笛攻击间隔", lines)
        self.assertNotIn("千早振", lines)

    def test_unknown_mode_raises(self):
        with self.assertRaises(ValueError):
            clean_text_lines("阿赫玛尔", mode="invalid")


class ExtractMetadataTests(unittest.TestCase):
    def test_field_kind_distinguishes_names_and_prose(self):
        for file, field in [
            ("Achievement.json", "[].Title"),
            ("Weapon.json", "[].Affix.Name"),
            ("Reliquary.json", "[].Name"),
            ("Material.json", "[].Name"),
            ("Furniture.json", "[].Name"),
            ("Avatar/1.json", "Name"),
            ("Avatar/1.json", "FetterInfo.Native"),
            ("Avatar/1.json", "SkillDepot.Skills[].Name"),
        ]:
            with self.subTest(file=file, field=field):
                self.assertEqual(field_kind(file, field), "name")

        for file, field in [
            ("Achievement.json", "[].Description"),
            ("Weapon.json", "[].Description"),
            ("Avatar/1.json", "FetterInfo.Fetters[].Context"),
            ("Avatar/1.json", "SkillDepot.Skills[].Description"),
        ]:
            with self.subTest(file=file, field=field):
                self.assertEqual(field_kind(file, field), "prose")

    def test_field_values_retains_location(self):
        self.assertEqual(
            list(field_values({"Skills": [{"Name": "神里流"}]}, "Skills[].Name")),
            [("神里流", "$.Skills[0].Name")],
        )

    def test_same_text_newly_becomes_a_name_is_not_lost(self):
        def fake_records(snapshot):
            return [("慈爱的教导", "name" if snapshot == "new" else "prose", "Material.json:$[1].Name")]

        with patch("extract_words.metadata_records", fake_records):
            groups = extract_words.new_text_groups("old", "new")
        self.assertEqual(groups[0][1][0]["kind"], "name")

    def test_extract_metadata_supports_names_only_and_split_kinds_without_npc(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake_repo = root / "Snap.Metadata"
            (fake_repo / ".git").mkdir(parents=True)
            dictionary = root / "yuanshen.dict.yaml"
            dictionary.write_text("---\nname: test\n...\n已有词条\n", encoding="utf-8")

            old_records = [
                ("旧专名", "name", "Material.json:$[0].Name"),
                ("旧对白内容", "prose", "Avatar/1.json:$.FetterInfo.Fetters[0].Context"),
            ]
            new_records = [
                *old_records,
                ("已有词条", "name", "Material.json:$[1].Name"),
                ("「慈爱」的教导", "name", "Material.json:$[2].Name"),
                ("这是一段剧情对白，包含「新秘密」", "prose", "Avatar/1.json:$.FetterInfo.Fetters[1].Context"),
            ]

            def fake_snapshot(_repo, rev, _root, rebuild=False):
                return (f"{rev}000000000000", root / rev)

            def fake_metadata(snapshot):
                return old_records if snapshot.name == "old" else new_records

            with (
                patch("extract_words.extract_snapshot", side_effect=fake_snapshot),
                patch("extract_words.commit_subject", return_value="test commit"),
                patch("extract_words.metadata_records", side_effect=fake_metadata),
            ):
                # 1. 全量 + 分类输出
                out_all = root / "after_del.txt"
                res_all = extract_words.extract_metadata(
                    "old",
                    "new",
                    metadata_repo=fake_repo,
                    dictionary_path=dictionary,
                    output_path=out_all,
                    snapshot_root=root / ".snapshots",
                    raw_text_path=root / "new_texts.jsonl",
                    split_kinds=True,
                )
                self.assertEqual(res_all.name_words, ["慈爱的教导"])
                self.assertIn("新秘密", res_all.prose_words)
                self.assertNotIn("已有词条", res_all.words)
                self.assertEqual(
                    res_all.names_output_path.read_text(encoding="utf-8").splitlines(),
                    ["慈爱的教导"],
                )
                self.assertIn(
                    "新秘密",
                    res_all.prose_output_path.read_text(encoding="utf-8").splitlines(),
                )

                # 2. --names-only 只保留命名字段
                out_names = root / "only_names.txt"
                res_names = extract_words.extract_metadata(
                    "old",
                    "new",
                    metadata_repo=fake_repo,
                    dictionary_path=dictionary,
                    output_path=out_names,
                    snapshot_root=root / ".snapshots",
                    raw_text_path=None,
                    include_prose=False,
                )
                self.assertEqual(res_names.words, ["慈爱的教导"])
                self.assertEqual(res_names.prose_words, [])


class StandaloneCleanTests(unittest.TestCase):
    def test_clean_single_npc_file_without_touching_dictionary(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dictionary = root / "yuanshen.dict.yaml"
            dictionary.write_text("---\nname: test\n...\n阿斯莫代\n", encoding="utf-8")
            dict_before = dictionary.read_bytes()

            npc = root / "final_npc.txt"
            npc.write_text(
                "\n".join(
                    [
                        "「温妮莎」",
                        "阿斯莫代",
                        "莫罗佐娃",
                        "莫罗佐娃",
                        "「温妮莎」",
                        "歼极之天光，协议启动。",
                        "abc123",
                        "一",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            out = root / "npc_cleaned.txt"

            update_dictionary.main(
                ["clean", str(npc), "-o", str(out), "--dictionary", str(dictionary)]
            )

            self.assertEqual(dictionary.read_bytes(), dict_before)
            self.assertEqual(
                out.read_text(encoding="utf-8").splitlines(),
                ["温妮莎", "莫罗佐娃", "歼极之天光", "协议启动"],
            )

    def test_clean_supports_in_place_exclude_and_max_length_collect(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "list.txt"
            target.write_text(
                "旧词条\n新词条\n超长测试词条一二三四五六\n新词条\n",
                encoding="utf-8",
            )
            ref = root / "old.txt"
            ref.write_text("「旧词条」\n", encoding="utf-8")
            over_file = root / "over_length.txt"

            update_dictionary.main(
                [
                    "clean",
                    str(target),
                    "--in-place",
                    "--no-dict-filter",
                    "--exclude",
                    str(ref),
                    "--max-length",
                    "10",
                    "--over-length-output",
                    str(over_file),
                ]
            )
            self.assertEqual(target.read_text(encoding="utf-8").splitlines(), ["新词条"])
            self.assertEqual(
                over_file.read_text(encoding="utf-8").splitlines(),
                ["超长测试词条一二三四五六"],
            )

    def test_extract_npc_from_file_skips_build_script(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            npc = root / "final_npc.txt"
            npc.write_text("「天理」\n阿斯莫代\n", encoding="utf-8")
            out = root / "npc_out.txt"
            with patch("update_dictionary.subprocess.run") as mock_run:
                update_dictionary.main(
                    [
                        "extract-npc",
                        "--from-file",
                        str(npc),
                        "-o",
                        str(out),
                        "--no-dict-filter",
                    ]
                )
            mock_run.assert_not_called()
            self.assertEqual(out.read_text(encoding="utf-8").splitlines(), ["天理", "阿斯莫代"])


class DefaultPrepareEntryTests(unittest.TestCase):
    def test_main_without_args_runs_prepare_with_constants_and_dedups_against_dict(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake_meta_repo = root / "Snap.Metadata"
            (fake_meta_repo / ".git").mkdir(parents=True)
            fake_npc_project = root / "Genshin_NPC_DATA"
            fake_npc_project.mkdir()
            (fake_npc_project / "build.py").write_text("# stub\n", encoding="utf-8")
            fake_npc_repo = root / "animegamedata2"
            fake_npc_repo.mkdir()
            work_dir = root / "npc_work"

            dictionary = root / "yuanshen.dict.yaml"
            dictionary.write_text("---\nname: test\n...\n已有词条\n已有角色\n", encoding="utf-8")
            dict_before = dictionary.read_bytes()
            output_file = root / "after_del.txt"

            old_records = [("旧专名", "name", "Material.json:$[0].Name")]
            new_records = [
                *old_records,
                ("已有词条", "name", "Material.json:$[1].Name"),
                ("「慈爱」的教导", "name", "Material.json:$[2].Name"),
                ("温妮莎", "name", "Material.json:$[3].Name"),
            ]

            def fake_snapshot(_repo, rev, _root, rebuild=False):
                return (f"{rev}000000000000", root / rev)

            def fake_metadata(snapshot):
                return old_records if snapshot.name == "snap_old_1" else new_records

            npc_calls = []

            def fake_npc_subprocess(cmd, check):
                npc_calls.append(cmd)
                out_idx = cmd.index("--output") + 1
                npc_out = Path(cmd[out_idx]) / "final_npc.txt"
                npc_out.write_text(
                    "已有角色\n温妮莎\n莫罗佐娃\n莫罗佐娃\n「阿斯莫代」\n",
                    encoding="utf-8",
                )

            with (
                patch.object(update_dictionary, "SNAP_OLD_COMMIT", "snap_old_1"),
                patch.object(update_dictionary, "SNAP_NEW_COMMIT", "snap_new_2"),
                patch.object(update_dictionary, "ANIME_OLD_COMMIT", "anime_old_3"),
                patch.object(update_dictionary, "ANIME_NEW_COMMIT", "anime_new_4"),
                patch.object(update_dictionary, "DEFAULT_DICTIONARY_PATH", dictionary),
                patch.object(extract_words, "DEFAULT_METADATA_PATH", fake_meta_repo),
                patch.object(extract_words, "DEFAULT_OUTPUT_PATH", output_file),
                patch.object(extract_words, "DEFAULT_RAW_TEXT_PATH", root / "new_texts.jsonl"),
                patch.object(extract_words, "DEFAULT_SNAPSHOT_ROOT", root / ".snapshots"),
                patch.object(update_dictionary, "BASE_DIR", root / "fake_base"),
                patch("update_dictionary.subprocess.run", side_effect=fake_npc_subprocess),
                patch("extract_words.extract_snapshot", side_effect=fake_snapshot),
                patch("extract_words.commit_subject", return_value="test commit"),
                patch("extract_words.metadata_records", side_effect=fake_metadata),
                patch("update_dictionary.merge_module.merge") as mock_merge,
            ):
                # 无参数直接运行，等价于 `python update_dictionary.py`
                update_dictionary.main([])

            mock_merge.assert_not_called()
            self.assertEqual(dictionary.read_bytes(), dict_before)
            self.assertEqual(len(npc_calls), 1)
            self.assertIn("anime_old_3", npc_calls[0])
            self.assertIn("anime_new_4", npc_calls[0])
            # 词典已有的“已有词条”“已有角色”均被过滤；两源重叠的“温妮莎”与 NPC 内部重复的“莫罗佐娃”仅保留一条
            self.assertEqual(
                output_file.read_text(encoding="utf-8").splitlines(),
                ["慈爱的教导", "温妮莎", "莫罗佐娃", "阿斯莫代"],
            )

    def test_main_with_prepare_flags_directly_routes_to_prepare(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake_meta_repo = root / "Snap.Metadata"
            (fake_meta_repo / ".git").mkdir(parents=True)
            dictionary = root / "yuanshen.dict.yaml"
            dictionary.write_text("---\nname: test\n...\n已有词条\n", encoding="utf-8")
            output_file = root / "custom_after_del.txt"

            old_records = []
            new_records = [
                ("「慈爱」的教导", "name", "Material.json:$[0].Name"),
                ("这是一段剧情对白，包含「新秘密」", "prose", "Avatar/1.json:$.FetterInfo.Fetters[0].Context"),
            ]

            def fake_snapshot(_repo, rev, _root, rebuild=False):
                return (f"{rev}000000000000", root / rev)

            def fake_metadata(snapshot):
                return old_records if snapshot.name == "s1" else new_records

            with (
                patch.object(update_dictionary, "SNAP_OLD_COMMIT", "s1"),
                patch.object(update_dictionary, "SNAP_NEW_COMMIT", "s2"),
                patch.object(update_dictionary, "ANIME_OLD_COMMIT", ""),
                patch.object(update_dictionary, "ANIME_NEW_COMMIT", ""),
                patch("update_dictionary.subprocess.run") as mock_run,
                patch("extract_words.extract_snapshot", side_effect=fake_snapshot),
                patch("extract_words.commit_subject", return_value="test commit"),
                patch("extract_words.metadata_records", side_effect=fake_metadata),
            ):
                update_dictionary.main(
                    [
                        "--names-only",
                        "--metadata",
                        str(fake_meta_repo),
                        "--dictionary",
                        str(dictionary),
                        "-o",
                        str(output_file),
                        "--raw-output",
                        str(root / "raw.jsonl"),
                        "--snapshots",
                        str(root / ".snapshots"),
                    ]
                )

            mock_run.assert_not_called()
            self.assertEqual(output_file.read_text(encoding="utf-8").splitlines(), ["慈爱的教导"])

    def test_prepare_anime_only_and_validation_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fake_npc_project = root / "Genshin_NPC_DATA"
            fake_npc_project.mkdir()
            (fake_npc_project / "build.py").write_text("# stub\n", encoding="utf-8")
            dictionary = root / "yuanshen.dict.yaml"
            dictionary.write_text("---\nname: test\n...\n天理\n", encoding="utf-8")
            output_file = root / "after_del.txt"

            def fake_npc_subprocess(cmd, check):
                out_idx = cmd.index("--output") + 1
                (Path(cmd[out_idx]) / "final_npc.txt").write_text("天理\n「温妮莎」\n温妮莎\n", encoding="utf-8")

            with patch("update_dictionary.subprocess.run", side_effect=fake_npc_subprocess):
                res = update_dictionary.prepare_candidates(
                    snap_old="",
                    snap_new="",
                    anime_old="a1",
                    anime_new="a2",
                    npc_project=fake_npc_project,
                    npc_repo=root / "animegamedata2",
                    work_dir=root / "npc_work",
                    dictionary_path=dictionary,
                    output_path=output_file,
                )
            self.assertEqual(res.words, ["温妮莎"])
            self.assertEqual(output_file.read_text(encoding="utf-8").splitlines(), ["温妮莎"])

            # 只填半边或全空均报错
            with self.assertRaises(ValueError):
                update_dictionary.prepare_candidates(snap_old="s1", snap_new="", anime_old="", anime_new="")
            with self.assertRaises(ValueError):
                update_dictionary.prepare_candidates(snap_old="", snap_new="", anime_old="a1", anime_new="")
            with self.assertRaises(ValueError):
                update_dictionary.prepare_candidates(snap_old="", snap_new="", anime_old="", anime_new="")


class MergeTests(unittest.TestCase):
    def test_generator_failure_does_not_overwrite_either_dictionary(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            dictionary = base / "yuanshen.dict.yaml"
            fcitx = base / "yuanshen_fcitx5.txt"
            dictionary.write_text("---\nname: test\n...\n阿赫玛尔\n", encoding="utf-8")
            fcitx.write_text("existing", encoding="utf-8")
            before = dictionary.read_bytes(), fcitx.read_bytes()
            with patch("merge.subprocess.run", side_effect=subprocess.CalledProcessError(1, "generator")):
                with self.assertRaises(subprocess.CalledProcessError):
                    merge.merge(dictionary)
            self.assertEqual((dictionary.read_bytes(), fcitx.read_bytes()), before)

    def test_over_length_only_checks_incoming_skips_existing_and_collects_to_file(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            dictionary = base / "yuanshen.dict.yaml"
            # 旧词库里已有一条 12 字词条，必须跳过检查并原样保留
            existing_long = "甲乙丙丁戊己庚辛壬癸甲乙"
            dictionary.write_text(
                f"---\nname: test\n...\n阿赫玛尔\n{existing_long}\n",
                encoding="utf-8",
            )
            over_file = base / "over_length.txt"
            # 预设超长文件里有一条旧遗留（已手动加入词库）和一条尚未加入的词条
            over_file.write_text(f"{existing_long}\n此前待定超长词条一二三四\n", encoding="utf-8")

            additions = base / "after_del.txt"
            additions.write_text(
                f"{existing_long}\n子丑寅卯辰巳午未申酉戌\n温妮莎\n子丑寅卯辰巳午未申酉戌\n",
                encoding="utf-8",
            )

            def fake_run(cmd, cwd, check):
                if Path(cmd[0]).name == "genshin_pinyin_add.exe":
                    (Path(cwd) / "yuanshen_fcitx5.txt").write_text("fake\tfake\t1\n", encoding="utf-8")

            with patch("merge.subprocess.run", side_effect=fake_run):
                result = merge.merge(
                    dictionary,
                    additions,
                    over_length_output=over_file,
                )

            self.assertEqual(result.over_length_rows, 1)
            self.assertEqual(result.over_length_path, over_file)
            _, entries = read_dictionary(dictionary)
            words = [e.word for e in entries]
            # 旧超长词保留，合规新词入库，新增超长词未自动入库
            self.assertEqual(words, ["阿赫玛尔", existing_long, "温妮莎"])
            # 超长文件自动剔除已入库的旧词，保留未入库项并追加本次新增超长词
            self.assertEqual(
                over_file.read_text(encoding="utf-8").splitlines(),
                ["此前待定超长词条一二三四", "子丑寅卯辰巳午未申酉戌"],
            )

    def test_allow_long_permits_manual_merge_of_over_length_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            dictionary = base / "yuanshen.dict.yaml"
            dictionary.write_text("---\nname: test\n...\n阿赫玛尔\n", encoding="utf-8")
            over_file = base / "over_length.txt"
            additions = base / "manual_long.txt"
            additions.write_text("子丑寅卯辰巳午未申酉戌\n", encoding="utf-8")

            def fake_run(cmd, cwd, check):
                if Path(cmd[0]).name == "genshin_pinyin_add.exe":
                    (Path(cwd) / "yuanshen_fcitx5.txt").write_text("fake\tfake\t1\n", encoding="utf-8")

            with patch("merge.subprocess.run", side_effect=fake_run):
                result = merge.merge(
                    dictionary,
                    additions,
                    allow_long=True,
                    over_length_output=over_file,
                )

            self.assertEqual(result.over_length_rows, 0)
            self.assertFalse(over_file.exists())
            _, entries = read_dictionary(dictionary)
            self.assertEqual([e.word for e in entries], ["阿赫玛尔", "子丑寅卯辰巳午未申酉戌"])

    def test_merge_multiple_files_atomically_updates_both_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            dictionary = base / "yuanshen.dict.yaml"
            dictionary.write_text(
                "---\nname: yuanshen\n...\n美露莘\tmei lu xin\t100\n",
                encoding="utf-8",
            )
            fcitx = base / "yuanshen_fcitx5.txt"
            f1 = base / "a.txt"
            f2 = base / "b.txt"
            f1.write_text("阿赫玛尔\n美露莘\n", encoding="utf-8")
            f2.write_text("温妮莎\n阿赫玛尔\n", encoding="utf-8")

            def fake_run(cmd, cwd, check):
                exe_name = Path(cmd[0]).name
                if exe_name == "genshin_pinyin_add.exe":
                    (Path(cwd) / "yuanshen_fcitx5.txt").write_text("fake\tfake\t1\n", encoding="utf-8")

            with patch("merge.subprocess.run", side_effect=fake_run):
                result = merge.merge(dictionary, [f1, f2])

            self.assertEqual(result.output_rows, 3)
            _, entries = read_dictionary(dictionary)
            self.assertEqual(
                entries,
                [
                    Entry("美露莘", ("mei lu xin", "100")),
                    Entry("阿赫玛尔"),
                    Entry("温妮莎"),
                ],
            )
            self.assertEqual(fcitx.read_text(encoding="utf-8"), "fake\tfake\t1\n")


if __name__ == "__main__":
    unittest.main()
