from copy import deepcopy

from django.core.validators import EMPTY_VALUES
from django.db import models
from django.forms import NullBooleanField as _NullBooleanFieldOriginal, IntegerField as _IntegerField
from django.forms.widgets import Widget as _Widget
from django.utils import formats
from django_filters.fields import IsoDateTimeField
from django_filters.filters import DateTimeFilter as _DateTimeFilterOriginal
from django_filters.rest_framework import BooleanFilter as _BooleanFilterOriginal, CharFilter
from django.core.exceptions import ValidationError as DjangoValidationError
from django_filters.rest_framework import (
    FilterSet as _DrfFilterSet,
    BaseInFilter,
    NumberFilter as _NumberFilter,
)


def strtobool(value):
    """Parse the boolean spellings accepted by the existing API filters."""
    value = value.lower()
    if value in ('y', 'yes', 't', 'true', 'on', '1'):
        return True
    if value in ('n', 'no', 'f', 'false', 'off', '0'):
        return False
    raise ValueError(f'invalid truth value {value!r}')


class _EmptyValue(object):
    pass


class _InvalidValue(object):
    pass


empty_value = _EmptyValue()
invalid_value = _InvalidValue()


class _NullBooleanSelect(_Widget):
    def value_from_datadict(self, data, files, name):
        if name not in data:
            return empty_value
        value = data[name]
        if isinstance(value, str):
            value = value.lower()
        return {
            'true': True,
            True: True,
            '1': True,
            1: True,
            'false': False,
            False: False,
            '0': False,
            0: False,
        }.get(value, invalid_value)


class _NullBooleanField(_NullBooleanFieldOriginal):
    empty_values = tuple(list(EMPTY_VALUES) + [empty_value, ])
    widget = _NullBooleanSelect

    def to_python(self, value):
        if value == invalid_value:
            return value
        return super(_NullBooleanField, self).to_python(value)

    def clean(self, value):
        if value == invalid_value:
            raise DjangoValidationError('Valid boolean value required', code='invalid')
        return super(_NullBooleanField, self).clean(value)


class BlankCharFilter(CharFilter):
    """
    https://django-filter.readthedocs.io/en/master/guide/tips.html#filtering-by-an-empty-string
    must be a legal workaround
    """
    _skipped = '__SKIPPED__'

    def __init__(self, query_param=None, *args, **kwargs):
        kwargs.setdefault('help_text', 'Empty string is allowed.')
        self._query_param = query_param
        super().__init__(*args, **kwargs)

    def filter(self, qs, value):
        value_raw = self.parent.request.query_params.get(self._query_param or self.field_name, self._skipped)
        if value_raw != '':
            return super().filter(qs, value)

        qs = self.get_method(qs)(**{'%s__%s' % (self.field_name, self.lookup_expr): ''})
        return qs.distinct() if self.distinct else qs


class BooleanFilter(_BooleanFilterOriginal):
    """
    Customized for more predictable True / False values
    and to allow "strict" filterset mode (invalid values return empty qeryset)
    """
    field_class = _NullBooleanField

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('widget', _NullBooleanSelect)
        kwargs.setdefault('help_text', 'Wide range of bool-like values are accepted.')
        super().__init__(*args, **kwargs)


class IntegerFilter(_NumberFilter):
    field_class = _IntegerField


class IntegerInFilter(BaseInFilter):
    field_class = _IntegerField


class DateTimeField(IsoDateTimeField):
    """
    iso8601 + iso + localized formats
    """
    @property
    def input_formats(self):
        return [IsoDateTimeField.ISO_8601, ] + list(formats.get_format_lazy('DATETIME_INPUT_FORMATS'))


class DateTimeFilter(_DateTimeFilterOriginal):
    field_class = DateTimeField


_FILTER_DEFAULTS = deepcopy(_DrfFilterSet.FILTER_DEFAULTS)
_FILTER_DEFAULTS.update({
    # Patch because of DRF's BooleanFilter has very strange set of values (like true is not True)
    models.BooleanField: {'filter_class': BooleanFilter},
    # Patch because of DRF's IsoDateTimeFilter support only iso8601 / django-filter's  don't support iso8601
    models.DateTimeField: {'filter_class': DateTimeFilter},
})


class ImprovedFilterSet(_DrfFilterSet):
    FILTER_DEFAULTS = _FILTER_DEFAULTS
