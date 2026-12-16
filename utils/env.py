import os


def load_from_module(modulepath):
    module_dict = __import__(modulepath).__dict__
    for obj_name, value in module_dict.items():
        if is_valid_var_name(obj_name):
            os.environ.setdefault(obj_name, value)


def is_valid_var_name(name):
    return name == name.upper() and not name.startswith('_')


def is_true(env_var_name, default=''):
    return os.environ.get(env_var_name, default).lower() in ('true', 'yes', '1')
