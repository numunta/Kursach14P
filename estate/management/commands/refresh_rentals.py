from django.core.management.base import BaseCommand

from estate.services import refresh_all


class Command(BaseCommand):
    help = 'Помечает просроченные платежи и завершает договоры с истёкшим сроком. Запускать раз в сутки.'

    def handle(self, *args, **options):
        overdue, completed = refresh_all()
        self.stdout.write(self.style.SUCCESS(f'Просрочено платежей: {overdue}, завершено договоров: {completed}'))
