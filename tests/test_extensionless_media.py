"""2026-12-03, аудит D:/ -> D:/__PhotoArchive__: медиа без расширения раньше молча терялось.

file_type() возвращал "other" для имени без точки в basename, и `_walk_dir()` пропускал файл
целиком. Реальный случай: семейное видео 484 МБ (MP4, ftypisom/3gp4) с именем
`...\\Camera\\temp_video` -- единственный видеоролик вне архива. Теперь тип определяется по
первым байтам (_sniff_media_kind()) без всякого флага, а скопированный в архив extensionless-
файл попадает в пул дедупа следующего прогона (_walk_media_files()).

ffprobe здесь не спавнится: там, где нужен кодек-тип ISO-BMFF, m.ffprobe_json мокается --
то же соглашение, что и в test_probe_dat_as_video.py.
"""
import photosort_win as m


def _ftyp_isom_bytes() -> bytes:
    # Достаточно реальной сигнатуры: sniff смотрит только head[4:8] == b"ftyp"/brand.
    return b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2" + b"\x00" * 64


def _patch_video_ffprobe(monkeypatch):
    monkeypatch.setattr(
        m, "ffprobe_json",
        lambda path: {
            "streams": [{"codec_type": "video", "width": 320, "height": 240}],
            "format": {"duration": "1.0", "bit_rate": "1000"},
        },
    )
    # pHash кадров -- три реальных ffmpeg-вызова; для проверки копирования/дедупа не нужен.
    monkeypatch.setattr(m, "video_phash_3frames", lambda path, duration: [])


class TestSniffMediaKind:
    def test_iso_bmff_video_needs_ffprobe(self, tmp_path, monkeypatch):
        _patch_video_ffprobe(monkeypatch)
        p = tmp_path / "temp_video"
        p.write_bytes(_ftyp_isom_bytes())
        assert m._sniff_media_kind(str(p)) == "video"

    def test_iso_bmff_audio_brand_is_not_video(self, tmp_path, monkeypatch):
        def _boom(*a, **kw):
            raise AssertionError("аудио-бренд M4B не должен спавнить ffprobe")

        monkeypatch.setattr(m, "ffprobe_json", _boom)
        p = tmp_path / "temp_audio"
        p.write_bytes(b"\x00\x00\x00\x18ftypM4B \x00\x00\x02\x00M4B " + b"\x00" * 64)
        assert m._sniff_media_kind(str(p)) == "audio"

    def test_heif_brand_is_image_without_ffprobe(self, tmp_path, monkeypatch):
        def _boom(*a, **kw):
            raise AssertionError("HEIF -- изображение, не контейнер для ffprobe")

        monkeypatch.setattr(m, "ffprobe_json", _boom)
        p = tmp_path / "temp_photo"
        p.write_bytes(b"\x00\x00\x00\x18ftypheic\x00\x00\x02\x00heic" + b"\x00" * 64)
        assert m._sniff_media_kind(str(p)) == "image"

    def test_signatures_without_extension(self, tmp_path):
        cases = {
            "jpeg": (b"\xff\xd8\xff\xe0" + b"\x00" * 64, "image"),
            "png": (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "image"),
            "matroska": (b"\x1a\x45\xdf\xa3" + b"\x00" * 64, "video"),
            "avi": (b"RIFF" + b"\x00\x00\x00\x00" + b"AVI " + b"\x00" * 64, "video"),
            "mp3": (b"ID3" + b"\x00" * 64, "audio"),
            "text": (b"just a text file\n" * 4, "other"),
        }
        for name, (data, expected) in cases.items():
            p = tmp_path / name
            p.write_bytes(data)
            assert m._sniff_media_kind(str(p)) == expected, name

    def test_empty_and_missing_are_other(self, tmp_path):
        assert m._sniff_media_kind(str(tmp_path / "missing")) == "other"
        p = tmp_path / "empty"
        p.write_bytes(b"")
        assert m._sniff_media_kind(str(p)) == "other"


class TestClassifySourceFileType:
    def _cfg(self, tmp_path):
        return m.Config(source=str(tmp_path / "S"), target=str(tmp_path / "T"))

    def test_extensionless_video_classified(self, tmp_path, monkeypatch):
        _patch_video_ffprobe(monkeypatch)
        p = tmp_path / "temp_video"
        p.write_bytes(_ftyp_isom_bytes())
        assert m.classify_source_file_type(str(p), self._cfg(tmp_path)) == "video"

    def test_extensionless_jpeg_classified(self, tmp_path):
        p = tmp_path / "photo"
        p.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 64)
        assert m.classify_source_file_type(str(p), self._cfg(tmp_path)) == "image"

    def test_extensionless_audio_stays_other(self, tmp_path, monkeypatch):
        def _boom(*a, **kw):
            raise AssertionError("M4B-бренд не должен спавнить ffprobe")

        monkeypatch.setattr(m, "ffprobe_json", _boom)
        p = tmp_path / "audio"
        p.write_bytes(b"\x00\x00\x00\x18ftypM4B \x00\x00\x02\x00M4B " + b"\x00" * 64)
        assert m.classify_source_file_type(str(p), self._cfg(tmp_path)) == "other"

    def test_extensionless_text_stays_other(self, tmp_path):
        p = tmp_path / "notes"
        p.write_bytes(b"hello\n" * 100)
        assert m.classify_source_file_type(str(p), self._cfg(tmp_path)) == "other"

    def test_file_with_known_extension_never_sniffed(self, tmp_path, monkeypatch):
        def _boom(*a, **kw):
            raise AssertionError("известное расширение не требует чтения содержимого")

        monkeypatch.setattr(m, "_sniff_media_kind", _boom)
        p = tmp_path / "clip.mp4"
        p.write_bytes(b"whatever")
        assert m.classify_source_file_type(str(p), self._cfg(tmp_path)) == "video"


class TestBuildPipeline:
    def test_extensionless_mp4_copied_and_deduped_on_rerun(self, tmp_path, monkeypatch):
        _patch_video_ffprobe(monkeypatch)
        source = tmp_path / "source"
        album = source / "Album"
        album.mkdir(parents=True)
        (album / "temp_video").write_bytes(_ftyp_isom_bytes())

        target = tmp_path / "target"
        target.mkdir()
        workdir = tmp_path / "workdir"
        workdir.mkdir()
        cfg = m.Config(source=str(source), target=str(target), dry_run=False,
                       sample_limit=0, workdir=str(workdir))

        stats1, *_ = m.run(cfg, log=lambda *a, **k: None)
        dest = target / "Albums" / "Album" / "temp_video"
        assert dest.is_file()
        assert stats1["appended_videos"] == 1

        # Следующий прогон обязан увидеть скопированный extensionless-файл в Фазе 1
        # (_walk_media_files) и не копировать его второй раз.
        stats2, *_ = m.run(m.Config(source=str(source), target=str(target), dry_run=False,
                                    sample_limit=0, workdir=str(workdir)),
                           log=lambda *a, **k: None)
        assert stats2["appended_videos"] == 0
        assert stats2["skipped_present"] >= 1
        copies = [p for p in (target / "Albums").rglob("temp_video*")]
        assert copies == [dest]

    def test_extensionless_non_media_not_copied(self, tmp_path):
        source = tmp_path / "source"
        album = source / "Album"
        album.mkdir(parents=True)
        (album / "notes").write_bytes(b"not media\n")
        target = tmp_path / "target"
        target.mkdir()
        workdir = tmp_path / "workdir"
        workdir.mkdir()
        cfg = m.Config(source=str(source), target=str(target), dry_run=False,
                       sample_limit=0, workdir=str(workdir))

        stats, *_ = m.run(cfg, log=lambda *a, **k: None)
        assert stats["appended_images"] == 0
        assert stats["appended_videos"] == 0
        assert not (target / "Albums" / "Album" / "notes").exists()


class TestRound245:
    """Находки ревизора Раунда 245 (2026-12-03)."""

    def test_audio_with_attached_pic_is_not_video(self, tmp_path, monkeypatch):
        """245-4: вложенная обложка (attached_pic) не делает аудио видео."""
        monkeypatch.setattr(
            m, "ffprobe_json",
            lambda path: {"streams": [
                {"codec_type": "audio"},
                {"codec_type": "video", "width": 64, "height": 64,
                 "disposition": {"attached_pic": 1}},
            ]})
        p = tmp_path / "audio_with_cover"
        p.write_bytes(_ftyp_isom_bytes())
        assert m._sniff_media_kind(str(p)) == "audio"

    def test_m2ts_192_byte_packets_detected(self, tmp_path):
        """245-5: M2TS/MTS -- пакеты 192 байта, sync 0x47 на 4/196/388."""
        head = bytearray(512)
        head[4] = 0x47
        head[196] = 0x47
        head[388] = 0x47
        p = tmp_path / "camcorder_m2ts"
        p.write_bytes(bytes(head))
        assert m._sniff_media_kind(str(p)) == "video"

    def test_sniff_signature_knows_avif(self, tmp_path):
        """245-6: Паспорт не должен считать .avif несоответствием сигнатуры."""
        p = tmp_path / "photo.avif"
        p.write_bytes(b"\x00\x00\x00\x18ftypavif\x00\x00\x02\x00avif" + b"\x00" * 64)
        assert m.sniff_signature(str(p)) == "image"

    def test_extensionless_archive_member_is_media_candidate(self):
        """245-2: гейт распаковки не должен отбрасывать члена без расширения."""
        assert m._member_name_is_media_candidate("Camera/temp_video")
        assert not m._member_name_is_media_candidate("Camera/notes.txt")

    def test_extensionless_member_inside_zip_is_copied(self, tmp_path, monkeypatch):
        """245-2 end-to-end: zip с единственным членом без расширения должен распаковаться
        и дать видео в архиве (при наличии 7z; иначе скип)."""
        import os
        import shutil
        import zipfile
        import pytest

        sevenz = m.SEVENZIP_BIN
        if not (os.path.isfile(sevenz) or shutil.which(sevenz)):
            pytest.skip("7z не доступен в этом окружении")
        _patch_video_ffprobe(monkeypatch)

        source = tmp_path / "source"
        source.mkdir()
        zip_path = source / "Fam.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("Camera/temp_video", _ftyp_isom_bytes())
        target = tmp_path / "target"
        target.mkdir()
        workdir = tmp_path / "workdir"
        workdir.mkdir()
        cfg = m.Config(source=str(source), target=str(target), dry_run=False,
                       sample_limit=0, workdir=str(workdir))
        stats, *_ = m.run(cfg, log=lambda *a, **k: None)
        assert stats["appended_videos"] == 1
        copies = [p for p in target.rglob("temp_video")]
        assert len(copies) == 1 and copies[0].is_file()
