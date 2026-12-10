from django import forms
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm
from django.contrib.auth.models import User

from .models import Note, StudentProfile, StudyGroup, Subject


class CustomAuthenticationForm(AuthenticationForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = "Имя пользователя"
        self.fields['username'].widget.attrs.update({
            'autocomplete': 'username',
            'autocorrect': 'off',
            'autocapitalize': 'none',
            'spellcheck': 'false',
            'enterkeyhint': 'next',
        })
        self.fields['password'].label = "Пароль"
        self.fields['password'].widget.attrs.update({
            'autocomplete': 'current-password',
            'enterkeyhint': 'done',
        })


class NoteForm(forms.ModelForm):
    class Meta:
        model = Note
        fields = ['title', 'content', 'is_shared']
        labels = {
            'title': 'Заголовок/Тема:',
            'content': 'Текст заметки (конспект/дз):',
            'is_shared': 'Поделиться с одногруппниками',
        }
        widgets = {
            'title': forms.TextInput(attrs={'placeholder': 'Например: Конспект 1'}),
        }


class SubjectForm(forms.ModelForm):
    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        super().__init__(*args, **kwargs)

    class Meta:
        model = Subject
        fields = ['name']
        labels = {'name': 'Название предмета'}
        help_texts = {'name': 'До 100 символов'}
        widgets = {
            'name': forms.TextInput(attrs={'placeholder': 'Например: Базы данных'}),
        }

    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        if not name:
            raise forms.ValidationError("Обязательное поле")
        if self.user is not None:
            queryset = Subject.objects.filter(author=self.user)
            if self.instance.pk:
                queryset = queryset.exclude(pk=self.instance.pk)
            target = name.casefold()
            if any(existing.strip().casefold() == target for existing in queryset.values_list('name', flat=True)):
                raise forms.ValidationError("У вас уже есть предмет с таким названием.")
        return name


class UserRegistrationForm(UserCreationForm):
    group = forms.ModelChoiceField(
        queryset=StudyGroup.objects.order_by('name'),
        label="Ваша учебная группа",
        required=True,
        empty_label="Выберите группу",
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = UserCreationForm.Meta.fields

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = "Имя пользователя"
        self.fields['username'].help_text = "Не более 150 символов. Только буквы, цифры и @/./+/-/_"
        self.fields['username'].widget.attrs.update({
            'autocomplete': 'username',
            'autocorrect': 'off',
            'autocapitalize': 'none',
            'spellcheck': 'false',
            'enterkeyhint': 'next',
        })
        self.fields['password1'].label = "Пароль"
        self.fields['password1'].widget.attrs.update({
            'autocomplete': 'new-password',
            'enterkeyhint': 'next',
        })
        self.fields['password2'].label = "Подтверждение пароля"
        self.fields['password2'].help_text = ""
        self.fields['password2'].widget.attrs.update({
            'autocomplete': 'new-password',
            'enterkeyhint': 'next',
        })

    def save(self, commit=True):
        user = super().save(commit=False)
        if commit:
            user.save()
            StudentProfile.objects.create(user=user, group=self.cleaned_data['group'])
        return user


class ProfileGroupForm(forms.ModelForm):
    group = forms.ModelChoiceField(
        queryset=StudyGroup.objects.order_by('name'),
        label="Ваша учебная группа",
        required=True,
        empty_label="Выберите группу",
    )

    class Meta:
        model = StudentProfile
        fields = ['group']
