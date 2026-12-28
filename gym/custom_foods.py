from decimal import Decimal
from django import forms
from .models import CustomDietFood

GROUPS = ('Indian meals','Veg protein','Fruits','Vegetables','Grains','Beans & pulses','Nuts & seeds','Dairy','Eggs & meat','Oils & extras')
FOCUSES = ('Protein','Carbs','Fibre','Calcium','Iron','B12','Vitamin C')


def custom_catalogue():
    return [dict(data, id=f'custom-{pk}') for pk, data in CustomDietFood.objects.values_list('pk','data')]


class CustomFoodForm(forms.Form):
    name = forms.RegexField(r"^[\w .,'’()/&+-]+$",max_length=100)
    category = forms.ChoiceField(choices=[(v,v) for v in GROUPS + FOCUSES])
    diet = forms.ChoiceField(choices=[(v,v) for v in ('vegan','veg','egg','meat')])
    unit = forms.ChoiceField(choices=[(v,v) for v in ('g','piece','cup','tbsp')])
    quantity = forms.DecimalField(min_value=Decimal("0.1"),max_value=1000,decimal_places=2)
    grams_per_unit = forms.DecimalField(min_value=Decimal("0.1"),max_value=1000,decimal_places=2,required=False)
    kcal = forms.DecimalField(min_value=0,max_value=20000,decimal_places=2)

    protein = forms.DecimalField(min_value=0, max_value=1000, decimal_places=2, required=False)
    carbs = forms.DecimalField(min_value=0, max_value=1000, decimal_places=2, required=False)
    fat = forms.DecimalField(min_value=0, max_value=1000, decimal_places=2, required=False)
    fibre = forms.DecimalField(min_value=0, max_value=1000, decimal_places=2, required=False)

    def clean(self):
        values = super().clean()
        if self.errors:
            return values
        weight = 1 if values['unit']=='g' else values.get('grams_per_unit')
        if not weight:
            self.add_error('grams_per_unit','Enter the weight of one unit in grams.')
        elif not Decimal("0.1") <= values['quantity'] * weight <= 1000:
            self.add_error('quantity','Choose a serving weighing between 0.1 and 1000 g.')
        else:
            values['grams'] = float(values['quantity'] * weight)
            for key in ('protein', 'carbs', 'fat', 'fibre'):
                if values[key] is not None and values[key] > values['quantity'] * weight:
                    self.add_error(key, 'Cannot exceed serving weight.')
        return values

    def save(self):
        v=self.cleaned_data
        unit=v['unit']
        units={'g':1}
        if unit!='g':
            units[unit]=float(v['grams_per_unit'])
        data=dict(name=v['name'],detail='Owner-entered serving calories',status='custom',emoji='',diet=v['diet'],
                  defaultUnit=unit,portion=v['grams'],units=units,kcal=float(v['kcal'])*100/v['grams'],
                  tags=[v['category']] if v['category'] in FOCUSES else [],
                  groups=[v['category']] if v['category'] in GROUPS else [],micros={},
                  **{k:float(v[k])*100/v['grams'] if v[k] is not None else None
                     for k in ('protein','carbs','fat','fibre')})
        food=CustomDietFood.objects.create(data=data)
        return dict(data,id=f'custom-{food.pk}')
