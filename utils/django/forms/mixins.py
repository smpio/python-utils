
from django import forms
from django.contrib.contenttypes.models import ContentType
from django.db.models import ObjectDoesNotExist


class ContentTypeSingleChoiceModelFormMixin(object):

    content_type_field_name = None
    content_type_label = 'content label'
    content_type_required = True
    content_type_empty_label = None
    content_type_display_method = '__str__'
    content_type_models = []

    def get_content_type_field(self):
        field = self.content_type_field_name
        if not field:
            raise NotImplementedError("Please Implement this method")
        return field

    def get_content_type_label(self):
        return self.content_type_label

    def get_content_type_required(self):
        return self.content_type_required

    def get_content_type_empty_label(self):
        return self.content_type_empty_label

    def get_content_type_display_method(self):
        return self.content_type_display_method

    def get_content_type_models(self):
        return self.content_type_models

    def __init__(self, *args, **kwargs):
        super(ContentTypeSingleChoiceModelFormMixin, self).__init__(*args, **kwargs)
        self.get_content_type_field()  # check set field_name

        field = forms.ChoiceField()
        self.fields['content_type_field'] = field
        field.label = self.get_content_type_label()
        field.required = self.get_content_type_required()
        empty_label = self.get_content_type_empty_label()
        choices = set()
        if empty_label and not field.required:
            choices.add(('', empty_label))

        for model in self.get_content_type_models():
            app_label, model_name = model._meta.app_label, model._meta.object_name
            queryset = getattr(self, f'ct_query_filter_{model_name}', self.ct_query_filter)(model)
            for obj in queryset:
                choices.add((
                    f'{app_label}|{model_name}|{obj.pk}',
                    getattr(obj, self.get_content_type_display_method(), '__str__')()
                ))

        field.choices = choices

    def ct_query_filter(self, model):
        return model.objects.all()

    def _get_content_type_object(self, data):
        app_label, model_name, pk = data.split('|')
        try:
            content_type_mdoel = ContentType.objects.get(app_label=app_label, model=model_name.lower())
            model = content_type_mdoel.model_class()
            return model.objects.get(pk=pk)
        except ObjectDoesNotExist:
            return None

    def clean_content_type_field(self):
        data = self.cleaned_data['content_type_field']
        if not data and self.get_content_type_required():
            raise forms.ValidationError('Must be selected')
        if not self._get_content_type_object(self.cleaned_data['content_type_field']):
            raise forms.ValidationError('Not valid')
        return data

    def save(self, commit=True):
        obj = super(ContentTypeSingleChoiceModelFormMixin, self).save(commit=False)
        content_type_data = self.cleaned_data['content_type_field']
        if content_type_data:
            content_type_object = self._get_content_type_object(content_type_data)
            field = self.get_content_type_field()
            if hasattr(obj, field):
                setattr(obj, field, content_type_object)

        if commit:
            obj.save()

        return obj
