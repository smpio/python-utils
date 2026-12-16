# TODO: add test or get rid of
class ModuleRegistry(dict):
    def __init__(self, module_id_field=None):
        super().__init__()
        self.module_id_field = module_id_field

    def register(self, id):
        def decorator(module):
            self[id] = module
            if self.module_id_field is not None:
                setattr(module, self.module_id_field, id)
            return module
        return decorator


# TODO: add test or get rid of
class Registry:
    def __init__(self):
        self.map = {}
        self.loaded = False

    def get_list(self):
        self.load()
        return list(self.map.values())

    def register(self, cls):
        self.map[cls.id] = cls()

    def by_id(self, id):
        self.load()
        return self.map[id]

    def as_choices(self):
        self.load()
        for obj in self.get_list():
            yield obj.id, obj.name

    def load(self):
        pass
