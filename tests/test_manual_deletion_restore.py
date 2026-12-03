"""2026-12-03, аудит D:/ -> D:/__PhotoArchive__: архив -- изменяемое пользователем состояние.

Главный инвариант: если файла физически нет в архиве (пользователь удалил вручную), следующий
прогон обязан скопировать его заново из источника. Никакой кэш/реестр не может заменить
проверку фактического наличия файла на диске.

Обычные файлы уже работали так (пул дедупа строится из реального обхода архива в Фазе 1,
archive_cache -- только ускоритель хеширования существующих файлов); эти тесты закрепляют
инвариант от регрессий. DVD-реестр (dvd_units) был ГЛАВНЫМ исключением -- см.
test_dvd_unit_build.py, тесты 2026-12-03.
"""
from PIL import Image

import photosort_win as m


def _make_jpeg(path, color=(10, 120, 200)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (800, 600), color).save(path, quality=90)


def _cfg(source, target, workdir):
    return m.Config(source=str(source), target=str(target), dry_run=False,
                    sample_limit=0, workdir=str(workdir))


def _run(cfg):
    return m.run(cfg, log=lambda *a, **k: None)


def test_deleted_archive_file_is_restored_from_source(tmp_path):
    source = tmp_path / "source"
    _make_jpeg(source / "Album" / "photo1.jpg")
    target = tmp_path / "target"
    target.mkdir()
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    cfg = _cfg(source, target, workdir)

    stats1, *_ = _run(cfg)
    dest = target / "Albums" / "Album" / "photo1.jpg"
    assert dest.is_file()
    assert stats1["appended_images"] == 1

    dest.unlink()  # ручное удаление из архива

    stats2, *_ = _run(_cfg(source, target, workdir))
    assert dest.is_file()
    assert dest.read_bytes() == (source / "Album" / "photo1.jpg").read_bytes()
    assert stats2["appended_images"] == 1
    assert stats2["skipped_present"] == 0

    # archive_cache рядом с архивом не считается доказательством наличия файла и не должен
    # помешать восстановлению; после повторного прогона файл снова в пуле дедупа.
    stats3, *_ = _run(_cfg(source, target, workdir))
    assert stats3["appended_images"] == 0
    assert stats3["skipped_present"] >= 1


def test_deleted_album_folder_is_restored_from_source(tmp_path):
    source = tmp_path / "source"
    _make_jpeg(source / "Album" / "photo1.jpg")
    _make_jpeg(source / "Album" / "photo2.jpg", color=(200, 30, 30))
    target = tmp_path / "target"
    target.mkdir()
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    cfg = _cfg(source, target, workdir)

    _run(cfg)
    assert (target / "Albums" / "Album" / "photo1.jpg").is_file()

    import shutil
    shutil.rmtree(target / "Albums" / "Album")

    stats2, *_ = _run(_cfg(source, target, workdir))
    assert (target / "Albums" / "Album" / "photo1.jpg").is_file()
    assert (target / "Albums" / "Album" / "photo2.jpg").is_file()
    assert stats2["appended_images"] == 2
    assert stats2["skipped_present"] == 0
