import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        ("accounts", "0004_demo_identity"),
        (
            "workspaces",
            "0002_warehouse_workspace_currency_workspace_is_active_and_more",
        ),
    ]

    operations = [
        migrations.CreateModel(
            name="Job",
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
                ("source", models.CharField(max_length=12)),
                ("scenario", models.CharField(max_length=16)),
                ("start", models.DateField()),
                ("end", models.DateField()),
                ("state", models.CharField(default="queued", max_length=16)),
                ("revision", models.PositiveIntegerField()),
                ("version", models.PositiveIntegerField()),
                ("processed", models.PositiveBigIntegerField(default=0)),
                ("total", models.PositiveBigIntegerField()),
                ("checkpoint", models.PositiveBigIntegerField(default=0)),
                ("attempts", models.PositiveIntegerField(default=0)),
                ("reason", models.CharField(blank=True, max_length=128)),
                ("trace_id", models.CharField(max_length=32, unique=True)),
                ("scheduled_at", models.DateTimeField(null=True)),
                ("available_at", models.DateTimeField()),
                ("lease_until", models.DateTimeField(null=True)),
                ("lease_id", models.CharField(blank=True, max_length=32)),
                ("token_hash", models.CharField(max_length=64, unique=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                (
                    "member",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        to="accounts.workspacemembership",
                    ),
                ),
                (
                    "shop",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        to="workspaces.shop",
                    ),
                ),
                (
                    "warehouse",
                    models.ForeignKey(
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        to="workspaces.warehouse",
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="JobEvent",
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
                ("state", models.CharField(max_length=16)),
                ("checkpoint", models.PositiveBigIntegerField()),
                ("reason", models.CharField(blank=True, max_length=128)),
                ("time", models.DateTimeField(auto_now_add=True)),
                (
                    "job",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="syncjobs.job"
                    ),
                ),
            ],
        ),
        migrations.CreateModel(
            name="SyncOrder",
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
                ("order_key", models.CharField(max_length=64)),
                ("category", models.CharField(max_length=16)),
                ("day", models.DateField(null=True)),
                (
                    "job",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT, to="syncjobs.job"
                    ),
                ),
            ],
        ),
        migrations.AddConstraint(
            model_name="job",
            constraint=models.UniqueConstraint(
                condition=models.Q(("state", "running")),
                fields=("state",),
                name="one_running_order_sync",
            ),
        ),
        migrations.AddConstraint(
            model_name="syncorder",
            constraint=models.UniqueConstraint(
                fields=("job", "order_key"), name="unique_sync_order"
            ),
        ),
    ]
