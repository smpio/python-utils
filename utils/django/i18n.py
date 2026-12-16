from contextlib import contextmanager


@contextmanager
def language_context(lang):
    from django.utils import translation

    if lang is None:
        yield lang
    else:
        current_lang = translation.get_language()
        if lang == current_lang:
            yield lang
        else:
            translation.activate(lang)
            yield lang
            translation.activate(current_lang)
