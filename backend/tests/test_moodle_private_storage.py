import pytest
from lamb.moodle.storage import remove_retired_course_copies


def put(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'fixture')
    return path


def test_only_retired_course_directories_removed_on_repeated_upgrade(tmp_path):
    old = tmp_path / 'static/public/.moodle'
    root = tmp_path / 'data/moodle'
    copies = [put(base / owner / 'course-cache/2.json')
              for base in (old, root, root / 'legacy-cache-archive')
              for owner in ('1/7', '2/2')]
    keep = [put(root / path) for path in (
        'imports/1/7/originals/2', '1/7/results/2', '1/7/runs/2', '1/7/connection.json',
        'charts/1/7/2', '1/7/course-cache-old/2', 'imports/1/7/course-cache/keep',
        'legacy-cache-archive/1/7/other/2', 'course-cache/2')]
    keep.append(put(old / '1/7/other/2'))
    for _ in range(2):
        remove_retired_course_copies(old, root)
        assert all(not path.parent.exists() for path in copies)
        assert all(path.read_bytes() == b'fixture' for path in keep)


@pytest.mark.parametrize('level', ['1', '1/7', '1/7/course-cache', 'legacy-cache-archive'])
def test_link_never_redirects_course_cleanup(tmp_path, level):
    root = tmp_path / 'moodle'
    outside = tmp_path / 'outside'
    sentinels = [put(outside / name) for name in
                 ('1/7/course-cache/file', '7/course-cache/file', 'course-cache/file', 'file')]
    link = root / level
    link.parent.mkdir(parents=True)
    link.symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        remove_retired_course_copies(tmp_path / 'missing', root)
    assert all(path.exists() for path in sentinels)
