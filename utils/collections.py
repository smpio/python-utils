from collections import defaultdict


class AutocleaningDefaultdict(defaultdict):
    def __init__(self, default_factory, **kwargs):
        super().__init__(default_factory, **kwargs)
        self._default = default_factory()

    def __setitem__(self, key, value):
        if value == self._default:
            self.pop(key, None)
        else:
            super().__setitem__(key, value)

    def __missing__(self, key):
        return self.default_factory()


class Everything(object):
    def __contains__(self, item):
        return True


class MinMaxSet(object):
    def __init__(self, min_value, max_value):
        self.min_value = min_value
        self.max_value = max_value

    def __len__(self):
        return self.max_value - self.min_value + 1

    def __contains__(self, item):
        return self.min_value <= item <= self.max_value

    def __iter__(self):
        return iter(range(self.min_value, self.max_value + 1))
