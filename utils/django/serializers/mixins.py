import inspect
import traceback
from typing import Any, AnyStr, Dict, TYPE_CHECKING

from rest_framework import serializers
from rest_framework.serializers import raise_errors_on_nested_writes
from rest_framework.utils import model_meta


# TODO: class name is "writEable", but attribute is "writ_able" (both are valid English words)
class WriteableFieldsMixin:
    def get_extra_kwargs(self):
        extra_kwargs = super().get_extra_kwargs()

        all_fields = self.Meta.fields
        writable_fields = getattr(self.Meta, 'writable_fields', [])
        for field_name in all_fields:
            if field_name not in writable_fields:
                kwargs = extra_kwargs.get(field_name, {})
                kwargs['read_only'] = True
                extra_kwargs[field_name] = kwargs

        return extra_kwargs


class WriteOnceFieldsMixin:
    def _is_create(self):
        try:
            action = self.context.get('action') or self.context['view'].action
        except KeyError:
            # act most strictly if unknown
            action = None
        return action == 'create'

    def get_extra_kwargs(self):
        """
        NOTE: Meta.extra_kwargs won't affect declared fields
        """
        extra_kwargs = super().get_extra_kwargs()
        if not self._is_create():
            write_once_fields = getattr(self.Meta, 'write_once_fields', [])
            for field_name in write_once_fields:
                if field_name not in self._declared_fields:
                    kwargs = extra_kwargs.get(field_name, {})
                    kwargs['read_only'] = True
                    extra_kwargs[field_name] = kwargs
        return extra_kwargs

    def get_fields(self):
        """
        Handle declared fields which is not affected by Meta.extra_kwargs
        """
        fields = super().get_fields()
        if not self._is_create():
            write_once_fields = getattr(self.Meta, 'write_once_fields', [])
            for field_name in write_once_fields:
                if field_name in self._declared_fields:
                    fields[field_name].read_only = True
        return fields


class WritableNonRelationModelSerializerMixin(serializers.ModelSerializer if TYPE_CHECKING else object):
    """
    Designed to allow use super `create()`, `update()` with
    complex nested fields (like JSON objects) which is not a relation fields (like JSON fields).
    This allows you to separate some logic in another mixins,
    e.g. many to many relation handling.

    Behaviour on update: overwrite.
    """
    @classmethod
    def _is_parent_equal(cls, method):
        mro: tuple = inspect.getmro(cls)
        mixin_index = mro.index(WritableNonRelationModelSerializerMixin)
        mixin_parent = mro[mixin_index + 1]
        return getattr(mixin_parent, method.__name__) == method

    def _raise_errors_on_nested_writes(self, method_name: AnyStr, validated_data: Dict[str, Any]):
        """
        Like original `raise_errors_on_nested_writes()` but not raise assertion
        if field is not relational
        """
        model_cls = self.Meta.model
        model_fields_by_name_map = {f.name: f for f in model_cls._meta.get_fields()}
        validated_data_partial = {}

        for field in self._writable_fields:
            if field.source not in validated_data:
                continue
            is_nested_field = isinstance(field, serializers.BaseSerializer) and \
                isinstance(validated_data[field.source], (list, dict))
            if is_nested_field:
                model_field = model_fields_by_name_map.get(field.source)
                if not model_field.is_relation:
                    # this field is not relation, it is located directly in current model
                    # so we will skip it to not raise assertion
                    continue
            validated_data_partial[field.source] = validated_data[field.source]

        raise_errors_on_nested_writes(method_name, self, validated_data_partial)

    def create(self, validated_data):
        self._raise_errors_on_nested_writes('create', validated_data)
        assert self._is_parent_equal(serializers.ModelSerializer.create), (
            '`ModelSerializer.create` is redefined but wont be called.'
            f' The `{WritableNonRelationModelSerializerMixin.__name__}`'
            f' should be applied right after the {serializers.ModelSerializer.__name__}'
            ' or at least before any redefinition of `ModelSerializer.update`'
        )

        model_cls = self.Meta.model

        """
        The following code is a partial copy from `ModelSerializer.create` method
        """
        # Remove many-to-many relationships from validated_data.
        # They are not valid arguments to the default `.create()` method,
        # as they require that the instance has already been saved.
        info = model_meta.get_field_info(model_cls)
        many_to_many = {}
        for field_name, relation_info in info.relations.items():
            if relation_info.to_many and (field_name in validated_data):
                many_to_many[field_name] = validated_data.pop(field_name)

        try:
            instance = model_cls.objects.create(**validated_data)
        except TypeError:
            tb = traceback.format_exc()
            msg = (
                'Got a `TypeError` when calling `%s.objects.create()`. '
                'This may be because you have a writable field on the '
                'serializer class that is not a valid argument to '
                '`%s.objects.create()`. You may need to make the field '
                'read-only, or override the %s.create() method to handle '
                'this correctly.\nOriginal exception was:\n %s' %
                (
                    model_cls.__name__,
                    model_cls.__name__,
                    self.__class__.__name__,
                    tb
                )
            )
            raise TypeError(msg)

        # Save many-to-many relationships after the instance is created.
        if many_to_many:
            for field_name, value in many_to_many.items():
                field = getattr(instance, field_name)
                field.set(value)

        return instance

    def update(self, instance, validated_data):
        self._raise_errors_on_nested_writes('update', validated_data)
        assert self._is_parent_equal(serializers.ModelSerializer.update), (
            '`ModelSerializer.update` is oberwritten but wont be called.'
            f' The `{WritableNonRelationModelSerializerMixin.__name__}`'
            f' should be applied right after the {serializers.ModelSerializer.__name__}'
            ' or at least before any redefinition of `ModelSerializer.update`'
        )

        """
        The following code is a partial copy from `ModelSerializer.update` method
        """
        info = model_meta.get_field_info(instance)

        # Simply set each attribute on the instance, and then save it.
        # Note that unlike `.create()` we don't need to treat many-to-many
        # relationships as being a special case. During updates we already
        # have an instance pk for the relationships to be associated with.
        for attr, value in validated_data.items():
            if attr in info.relations and info.relations[attr].to_many:
                field = getattr(instance, attr)
                field.set(value)
            else:
                setattr(instance, attr, value)
        instance.save()

        return instance
