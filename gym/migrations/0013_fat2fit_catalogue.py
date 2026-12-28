from django.db import migrations

def seed(apps,schema_editor):
    Plan=apps.get_model('gym','Plan').objects.using(schema_editor.connection.alias)
    prices={'General':[2500,5000,7000,12000], 'Gym with PT':[4000,10500,18000,30000], 'Strength only (no treadmill/cycling)':[2000,4500,6000,10000], 'Locker':[350,750,1200,2000]}
    for title,amounts in prices.items():
        for months,amount in zip([1,3,6,12],amounts):
            Plan.get_or_create(name=f'{title} {months}M',defaults={'category':'locker' if title=='Locker' else 'fitness','days':months*30,'price_paise':amount*100,'includes_pt':title=='Gym with PT','available':True})
    for sessions,amount in [(26,10000),(60,25000),(90,30000)]:
        Plan.get_or_create(name=f'Super Personal Training {sessions} sessions',defaults={'category':'spt','days':1,'session_limit':sessions,'price_paise':amount*100,'includes_pt':True,'available':True})

class Migration(migrations.Migration):
    dependencies=[('gym','0012_trainer_measurement_calf_cm_and_more')]
    operations=[migrations.RunPython(seed,migrations.RunPython.noop)]
