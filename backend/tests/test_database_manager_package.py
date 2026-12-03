"""The database manager is a package of mixins (#611); these guards keep it that way.

Some mistakes here change behaviour without any error. Python imports the package and
ignores a lamb/database_manager.py left beside it, for example by a merge from a line
that still edits the old file. When two mixins define the same name, the first one in
the method resolution order wins.
"""
import importlib
import logging
import pkgutil
from pathlib import Path
from unittest import mock

import lamb.database_manager as package
from lamb.database_manager import LambDatabaseManager, LibraryStoreError

PACKAGE_DIR = Path(package.__file__).parent
CLASS_STATE = ('_system_org_initialized', '_ready_databases', '_initialization_lock')


def mixins():
    return LambDatabaseManager.__mro__[1:-1]


def test_the_package_is_imported_and_no_old_module_file_is_left_beside_it():
    assert Path(package.__file__).name == '__init__.py'
    assert not (PACKAGE_DIR.parent / 'database_manager.py').exists(), (
        'lamb/database_manager.py next to the package is never imported: move its changes into the mixin modules')


def test_every_member_is_defined_in_one_place():
    seen = {}
    for klass in mixins():
        for name in vars(klass):
            if name.startswith('__') and name.endswith('__'):
                continue
            assert name not in seen, f'{name} is defined in both {seen[name]} and {klass.__name__}'
            seen[name] = klass.__name__
    own = {name for name in vars(LambDatabaseManager) if not name.startswith('__')}
    assert not own & set(seen), f'a mixin redefines {own & set(seen)}'


def test_construction_and_once_per_process_state_live_on_the_manager_itself():
    for klass in mixins():
        assert '__init__' not in vars(klass), f'{klass.__name__} defines __init__'
        for name in CLASS_STATE:
            assert name not in vars(klass), f'{klass.__name__} defines {name}'
    for name in ('__init__', *CLASS_STATE):
        assert name in vars(LambDatabaseManager), name


def test_static_methods_stay_static_and_on_the_class_itself():
    # mock.patch.object(LambDatabaseManager, name, autospec=True) treats a method as static only
    # when the class itself defines it; inherited from a mixin, a call through an instance
    # would receive self and fail.
    for name in ('_provider_startup_defaults', 'assistant_has_rubric_for_eval'):
        assert isinstance(vars(LambDatabaseManager).get(name), staticmethod), name


def test_autospec_patching_a_static_method_works_through_an_instance():
    manager = LambDatabaseManager.__new__(LambDatabaseManager)
    with mock.patch.object(LambDatabaseManager, 'assistant_has_rubric_for_eval', autospec=True) as patched:
        patched.return_value = True
        assert manager.assistant_has_rubric_for_eval('{}') is True
    patched.assert_called_once_with('{}')


def test_one_library_error_class():
    from lamb.database_manager import libraries
    assert LibraryStoreError is libraries.LibraryStoreError
    assert issubclass(LibraryStoreError, Exception)


def test_every_module_logs_as_lamb_database_manager():
    expected = logging.getLogger('lamb.database_manager')
    assert package.logger is expected
    for info in pkgutil.iter_modules([str(PACKAGE_DIR)]):
        module = importlib.import_module(f'lamb.database_manager.{info.name}')
        if hasattr(module, 'logger'):
            assert module.logger is expected, info.name


def test_everything_the_module_exposed_is_still_importable_from_the_package():
    assert {'LambDatabaseManager', 'LibraryStoreError', 'logger'} <= set(package.__all__)
    for name in package.__all__:
        assert hasattr(package, name), name
