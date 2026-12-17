import re

from django.conf import settings
from django.core.exceptions import ValidationError

phone_re = re.compile(r'^\+?\d{10,15}$')


def validate_image_size(file):
    """Запрещает загрузку изображений больше MAX_IMAGE_SIZE."""
    limit = getattr(settings, 'MAX_IMAGE_SIZE', 3 * 1024 * 1024)
    if file and file.size > limit:
        raise ValidationError(f'Размер файла не должен превышать {limit // (1024 * 1024)} МБ.')


def validate_phone(value):
    cleaned = (value or '').replace(' ', '').replace('-', '')
    if cleaned and not phone_re.match(cleaned):
        raise ValidationError('Телефон: от 10 до 15 цифр, допускается + в начале.')
