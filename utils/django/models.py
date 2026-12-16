import json
from enum import EnumMeta

from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import models
from django.utils.encoding import smart_str


class EnumField(models.SmallIntegerField):
    """
    Used to make enum-choices in fields filterable by "in" lookup_type using their names, not values.
    Special class required to determine obviously when filter by name required
    and make FilterSet simpler because it allows do predefine required filter_class
    """
    def __init__(self, *args, **kwargs):
        if 'choices' not in kwargs:
            enum_class = kwargs.pop('enum_class', None)
            if not isinstance(enum_class, EnumMeta):
                raise TypeError(f'Excpected {EnumMeta.__name__}, got {type(enum_class).__name__}')
            self.enum_class = enum_class
            kwargs['choices'] = self._enum_choices()
        super().__init__(*args, **kwargs)

    def _enum_choices(self):
        return enum2choices(self.enum_class)

    def from_db_value(self, value, expression, connection):
        if value is None:
            return value
        return self.enum_class(value)

    def to_python(self, value):
        if isinstance(value, self.enum_class):
            return value

        if value is None:
            return value

        return self.enum_class(super().to_python(value))

    def deconstruct(self):
        name, path, args, kwargs = super(EnumField, self).deconstruct()
        if 'choices' in kwargs:
            kwargs.pop('choices')
        kwargs['enum_class'] = self.enum_class
        return name, path, args, kwargs


def enum2choices(enum):
    return [(item, item.name) for item in enum]


class CastOnAssignDescriptor:
    """
    A property descriptor which ensures that `field.to_python()` is called on _every_ assignment to the field.
    This used to be provided by the `django.db.models.subclassing.Creator` class, which in turn
    was used by the deprecated-in-Django-1.10 `SubfieldBase` class, hence the reimplementation here.
    """

    def __init__(self, field):
        self.field = field

    def __get__(self, obj, objtype=None):
        if obj is None:
            return self
        try:
            return obj.__dict__[self.field.name]
        except KeyError:
            raise AttributeError(
                "'{}' object has no attribute '{}'"
                .format(type(obj).__name__, self.field.name)
            )

    def __set__(self, obj, value):
        obj.__dict__[self.field.name] = self.field.to_python(value)


class TextJSONField(models.TextField):
    """Store serialized JSON in a text column."""

    def __init__(self, *args, **kwargs):
        self.dump_kwargs = {
            'cls': DjangoJSONEncoder
        }
        self.dump_kwargs.update(kwargs.pop('dump_kwargs', {}))
        self.load_kwargs = kwargs.pop('load_kwargs', {})

        super().__init__(*args, **kwargs)

    def contribute_to_class(self, cls, name, private_only=False):
        """
        Added to cast type on every assignment
        """
        super().contribute_to_class(
            cls=cls, name=name, private_only=private_only)
        setattr(cls, name, CastOnAssignDescriptor(self))

    def from_db_value(self, value, expression, connection):
        if value is None:
            return None
        return self.to_python(value=value)

    def to_python(self, value):
        """
        Convert the input JSON value into python structures, raises
        django.core.exceptions.ValidationError if the data can't be converted.
        """
        if self.blank and not value:
            return None
        if isinstance(value, str):
            try:
                return json.loads(value, **self.load_kwargs)
            except Exception as e:
                raise ValidationError(str(e))
        else:
            return value

    def validate(self, value, model_instance):
        """Check value is a valid JSON string, raise ValidationError on
        error."""
        if isinstance(value, str):
            super().validate(value, model_instance)
            try:
                json.loads(value)
            except Exception as e:
                raise ValidationError(str(e))

    def get_prep_value(self, value):
        """Convert value to JSON string before save"""
        if self.null is True and value is None:
            return
        try:
            return json.dumps(value, **self.dump_kwargs)
        except Exception as e:
            raise ValidationError(str(e))

    def value_to_string(self, obj):
        """Return value from object converted to string properly"""
        return smart_str(self.value_from_object(obj))

    def value_from_object(self, obj):
        """Return value dumped to string."""
        return self.get_prep_value(super().value_from_object(obj))

    def get_default(self):
        """Returns the default value for this field."""
        if self.has_default():
            if callable(self.default):
                return self.default()
            return self.default
        return None


class PeriodUnitField(models.PositiveSmallIntegerField):
    def __init__(self, *args, **kwargs):
        from utils.django.datetime import PeriodUnit
        units = (PeriodUnit.MILLISECOND, PeriodUnit.SECOND, PeriodUnit.MINUTE, PeriodUnit.HOUR, PeriodUnit.DAY,
                 PeriodUnit.WEEK, PeriodUnit.MONTH, PeriodUnit.YEAR)
        kwargs['choices'] = [(unit, PeriodUnit.unit_names[unit]) for unit in units]
        super().__init__(*args, **kwargs)


class CoercingEnumField(EnumField):
    """Accept enum members, names and integer values, including on assignment."""

    def __init__(self, *args, **kwargs):
        if 'choices' in kwargs:
            raise ValueError('Use "enum_class" instead "choices" arg')
        super().__init__(*args, **kwargs)

    def _enum_choices(self):
        return [(item.value, item.name) for item in self.enum_class]

    def contribute_to_class(self, cls, name, private_only=False):
        """
        Added to cast type on every assignment
        """
        super().contribute_to_class(
            cls=cls, name=name, private_only=private_only)
        setattr(cls, name, CastOnAssignDescriptor(self))

    def from_db_value(self, value, expression, connection):
        # converts a value as returned by the database to a Python object.
        if value is None:
            return value
        return self._value_to_enum_instance(value)

    def to_python(self, value):
        # converts the value (can be None, string or object) into the correct Python object
        if self.blank and not value:
            return None
        try:
            return self._value_to_enum_instance(value)
        except Exception as e:
            raise ValidationError(str(e))

    def get_prep_value(self, value):
        enum_instance = self._value_to_enum_instance(value)
        value = None if enum_instance is None else enum_instance.value
        return super().get_prep_value(value)

    def _value_to_enum_instance(self, value):
        if isinstance(value, self.enum_class):
            return value
        try:
            if isinstance(value, str) and value.isdigit():
                value = int(value)

            if isinstance(value, str):
                value = self.enum_class[value]
            elif isinstance(value, int):
                value = self.enum_class(value)
            elif hasattr(value, '__iter__'):
                value = [self._value_to_enum_instance(v) for v in value]
        except (KeyError, ValueError):
            raise ValueError('Unexpected value "{}"'.format(value))
        return value


class LongNameIndex(models.Index):
    """Allow existing index names up to 50 characters."""

    max_name_length = 50


def gfk_queryset(*gfk_fieldnames, **kwargs):
    from django.contrib.contenttypes.models import ContentType

    BaseClass = kwargs.get('baseclass', models.QuerySet)
    nothing = object()

    class GFKQuerySet(BaseClass):
        def filter(self, *args, **kwargs):
            for fieldname in gfk_fieldnames:
                value = kwargs.pop(fieldname, nothing)
                if value is nothing:
                    value = kwargs.pop(fieldname + '__exact', nothing)
                if value is not nothing:
                    if value is None:
                        kwargs[fieldname + '_content_type'] = None
                        kwargs[fieldname + '_object_id'] = None
                    else:
                        kwargs[fieldname + '_content_type'] = ContentType.objects.get_for_model(value)
                        kwargs[fieldname + '_object_id'] = value.pk
            return super(GFKQuerySet, self).filter(*args, **kwargs)

    return GFKQuerySet
