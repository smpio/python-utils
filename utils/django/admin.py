from django.contrib import admin
from django.core.paginator import Paginator
from django.urls import NoReverseMatch, reverse
from django.template.loader import render_to_string
from django.utils.functional import cached_property
from django.utils.html import format_html

from utils import attrs

from .db import db_statement_timeout, estimate_count_by_max_pk


class ModelAdmin(admin.ModelAdmin):
    def lookup_allowed(self, lookup, value, request):
        return True


class TimeLimitedPaginator(Paginator):
    """
    Paginator that enforces a timeout on the count operation.
    If the operations times out, an estimated count is returned instead.
    """
    timeout_count_s = 0.2

    @cached_property
    def count(self):
        count = 0

        def on_timeout():
            nonlocal count
            count = estimate_count_by_max_pk(self.object_list.model)

        with db_statement_timeout(timeout_s=self.timeout_count_s, on_timeout=on_timeout) as is_timeout:
            if not is_timeout:
                count = super().count

        return count


def template(template_name, **function_attrs):
    @staticmethod
    @attrs(**function_attrs)
    def render_field(obj):
        return render_to_string(template_name, {
            'obj': obj
        })
    return render_field


def edit_link(fieldname, **function_attrs):
    function_attrs.setdefault('short_description', ' '.join(fieldname.split('_')))
    function_attrs.setdefault('admin_order_field', fieldname)

    @staticmethod
    @attrs(**function_attrs)
    def render_field(obj):
        attr = getattr(obj, fieldname)
        if attr:
            try:
                edit_url = get_edit_url(attr)
            except NoReverseMatch:
                return attr
            return format_html('<a href="{}">{}</a>', edit_url, attr)
        else:
            pass
    return render_field


def queryset_field(fieldname, **function_attrs):
    function_attrs.setdefault('short_description', ' '.join(fieldname.split('_')))
    function_attrs.setdefault('admin_order_field', fieldname)

    @staticmethod
    @attrs(**function_attrs)
    def render_field(obj):
        return getattr(obj, fieldname)
    return render_field


def get_edit_url(obj):
    return reverse('admin:{}_{}_change'.format(obj._meta.app_label, obj._meta.model_name), args=(obj.pk,))
