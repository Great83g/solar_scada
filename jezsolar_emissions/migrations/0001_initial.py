import django.core.validators
import django.db.models.deletion
from decimal import Decimal
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
    ]

    operations = [
        migrations.CreateModel(
            name='SyncState',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('last_full_day', models.DateField(null=True)),
            ],
        ),
        migrations.CreateModel(
            name='GridFactor',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('valid_from', models.DateField(db_index=True, help_text='По времени станции. Новая запись с той же датой заменяет прежнюю в расчёте.', verbose_name='Применять с')),
                ('kg_per_kwh', models.DecimalField(decimal_places=6, max_digits=9, validators=[django.core.validators.MinValueValidator(Decimal('0'))], verbose_name='Коэффициент, кг CO₂/кВт·ч')),
                ('source', models.CharField(max_length=500, verbose_name='Источник или документ')),
                ('source_year', models.PositiveSmallIntegerField(validators=[django.core.validators.MinValueValidator(1900)], verbose_name='Год публикации')),
                ('entered_at', models.DateTimeField(auto_now_add=True, verbose_name='Время записи')),
            ],
            options={
                'verbose_name': 'коэффициент сети',
                'verbose_name_plural': 'Коэффициенты сети',
                'ordering': ['-valid_from', '-pk'],
                'constraints': [models.CheckConstraint(condition=models.Q(('kg_per_kwh__gte', 0)), name='jez_factor_nonnegative')],
            },
        ),
        migrations.CreateModel(
            name='EmissionHour',
            fields=[
                ('hour', models.DateTimeField(primary_key=True, serialize=False, verbose_name='Начало часа')),
                ('energy_kwh', models.DecimalField(decimal_places=6, max_digits=16, verbose_name='Фактическая выработка, кВт·ч')),
                ('source', models.CharField(choices=[('archive', 'Почасовой архив'), ('live', 'Онлайн-счётчики'), ('logger', 'Архив SmartLogger'), ('mixed', 'Онлайн и архив SmartLogger')], max_length=12, verbose_name='Источник выработки')),
                ('avoided_kg', models.DecimalField(decimal_places=9, max_digits=25, null=True, verbose_name='Предотвращённые выбросы, кг CO₂')),
                ('factor', models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, to='jezsolar_emissions.gridfactor', verbose_name='Версия коэффициента')),
            ],
            options={
                'verbose_name': 'час истории',
                'verbose_name_plural': 'Почасовая история CO₂',
                'ordering': ['-hour'],
                'constraints': [models.CheckConstraint(condition=models.Q(('energy_kwh__gte', 0)), name='jez_emission_energy_nonnegative'), models.CheckConstraint(condition=models.Q(models.Q(('avoided_kg__isnull', True), ('factor__isnull', True)), models.Q(('avoided_kg__gte', 0), ('avoided_kg__isnull', False), ('factor__isnull', False)), _connector='OR'), name='jez_emission_applied')],
            },
        ),
    ]
