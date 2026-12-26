import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ('accounts', '0004_demo_identity'),
        ('imports', '0001_ledger'),
        ('workspaces', '0002_warehouse_workspace_currency_workspace_is_active_and_more'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='Scan',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('period', models.CharField(max_length=7)),
                ('revision', models.PositiveIntegerField()),
                ('scheduled_at', models.DateTimeField()),
                ('version', models.PositiveIntegerField()),
                ('state', models.CharField(default='queued', max_length=16)),
                ('issues', models.JSONField(default=list)),
                ('time', models.DateTimeField(auto_now_add=True)),
                ('actor', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ('member', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='accounts.workspacemembership')),
                ('shop', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='workspaces.shop')),
            ],
        ),
        migrations.CreateModel(
            name='SourceRule',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('field', models.CharField(max_length=40)),
                ('source', models.CharField(max_length=128)),
                ('version', models.PositiveIntegerField()),
                ('actor', models.CharField(max_length=150)),
                ('time', models.DateTimeField(auto_now_add=True)),
                ('shop', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='workspaces.shop')),
            ],
        ),
        migrations.CreateModel(
            name='Conflict',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('field', models.CharField(max_length=40)),
                ('source', models.CharField(max_length=128)),
                ('file_id', models.CharField(max_length=64)),
                ('line', models.PositiveIntegerField()),
                ('raw', models.JSONField()),
                ('values', models.JSONField()),
                ('observed_at', models.DateTimeField()),
                ('version', models.PositiveIntegerField()),
                ('actor', models.CharField(max_length=150)),
                ('time', models.DateTimeField(auto_now_add=True)),
                ('state', models.CharField(default='pending', max_length=16)),
                ('reason', models.TextField(blank=True)),
                ('decided_by', models.CharField(blank=True, max_length=150)),
                ('decided_at', models.DateTimeField(null=True)),
                ('decided_version', models.PositiveIntegerField(null=True)),
                ('entry', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='imports.entry')),
                ('successor', models.OneToOneField(null=True, on_delete=django.db.models.deletion.PROTECT, related_name='approved_conflict', to='imports.entry')),
                ('rule', models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT, to='quality.sourcerule')),
            ],
        ),
        migrations.AddConstraint(
            model_name='sourcerule',
            constraint=models.UniqueConstraint(fields=('shop', 'field', 'version'), name='unique_source_rule_version'),
        ),
    ]
