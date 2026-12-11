from django.db import migrations

from core.models import avance_por_etapas


def recalcular(apps, schema_editor):
    """Una etapa en progreso ahora cuenta como media: recalcula los proyectos con etapas."""
    TrabajoMaestranza = apps.get_model('core', 'TrabajoMaestranza')
    for trabajo in TrabajoMaestranza.objects.filter(etapas__isnull=False).distinct():
        avance = avance_por_etapas(trabajo.etapas.all())
        if avance != trabajo.avance:
            TrabajoMaestranza.objects.filter(pk=trabajo.pk).update(avance=avance)


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0054_bitacora_proyectos_fabricacion'),
    ]

    operations = [
        migrations.RunPython(recalcular, migrations.RunPython.noop),
    ]
