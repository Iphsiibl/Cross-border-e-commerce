import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("accounts", "0004_demo_identity"),
        ("records", "0001_manual_record_history"),
        (
            "workspaces",
            "0002_warehouse_workspace_currency_workspace_is_active_and_more",
        ),
    ]

    operations = [
        migrations.CreateModel(
            name="Batch",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("source", models.CharField(max_length=128)),
                ("kind", models.CharField(max_length=16)),
                ("period", models.CharField(max_length=7)),
                ("version", models.PositiveIntegerField()),
                ("file_id", models.CharField(max_length=64)),
                ("template_version", models.CharField(max_length=32)),
                ("site", models.CharField(max_length=16)),
                ("timezone", models.CharField(max_length=64)),
                ("observed_at", models.DateTimeField()),
                ("actor", models.CharField(max_length=150)),
                ("time", models.DateTimeField(auto_now_add=True)),
                ("count", models.PositiveIntegerField()),
                (
                    "shop",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        to="workspaces.shop",
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="Entry",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("line", models.PositiveIntegerField()),
                ("record_id", models.TextField()),
                ("raw", models.JSONField()),
                ("values", models.JSONField()),
                ("status", models.CharField(max_length=16)),
                ("reason", models.TextField(blank=True)),
                (
                    "batch",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="imports.batch"
                    ),
                ),
                (
                    "linked",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="imports.entry",
                    ),
                ),
                (
                    "manual",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="records.record",
                    ),
                ),
                (
                    "previous",
                    models.OneToOneField(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="successor",
                        to="imports.entry",
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="ImportEvent",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                ("actor", models.CharField(max_length=150)),
                ("action", models.CharField(max_length=16)),
                ("version", models.PositiveIntegerField()),
                ("time", models.DateTimeField(auto_now_add=True)),
                ("success", models.BooleanField()),
                ("reason", models.CharField(max_length=64)),
                (
                    "batch",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="event",
                        to="imports.batch",
                    ),
                ),
                (
                    "member",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        to="accounts.workspacemembership",
                    ),
                ),
            ],
        ),
        migrations.AddConstraint(
            model_name="batch",
            constraint=models.UniqueConstraint(
                fields=("shop", "version"), name="unique_import_shop_version"
            ),
        ),
        migrations.AddConstraint(
            model_name="entry",
            constraint=models.UniqueConstraint(
                fields=("batch", "line"), name="unique_import_line"
            ),
        ),
    ]
