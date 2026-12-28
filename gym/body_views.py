from math import log10
from urllib.parse import urlencode

from django import forms
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from .models import Member, active_member_ids
from .views import allowed, page, with_package_status


# Each option has one input list, shared by the form and its server-side validation.
GROUPS = {
    'Body measurements': [
        ('bmi', 'Body mass index', 'Height and weight', 'height weight context'),
        ('waist', 'Waist-to-height ratio', 'Waist and height', 'waist height'),
        ('fat', 'Body fat', 'Tape measurements', 'sex height neck abdomen hips'),
        ('lean', 'Lean body mass', 'Weight and body fat %', 'weight fat_percent'),
        ('change', 'Weight change', 'Compare two weights', 'before weight'),
    ],
    'Energy & nutrition': [
        ('bmr', 'Resting calories (BMR)', 'Estimated energy at rest', 'age sex height weight'),
        ('tdee', 'Daily calories (TDEE)', 'Maintenance with activity', 'age sex height weight activity'),
        ('macros', 'Macronutrients', 'Protein, carbs and fat in grams', 'calories protein carbs'),
        ('protein', 'Protein intake', 'Use a chosen grams-per-kg target', 'weight rate'),
    ],
    'Training & units': [
        ('strength', 'Bench press · 1RM', 'Estimate from a completed set', 'load reps'),
        ('heart', 'Maximum heart rate', 'Age-based estimate', 'age'),
        ('pace', 'Running pace', 'Time and distance in km', 'distance minutes seconds'),
        ('units', 'Height & weight converter', 'Feet, inches, cm, kg and lb', 'conversion amount'),
    ],
}
TOOLS = {row[0]: row[1:] for group in GROUPS.values() for row in group}


def number(label, low, high, places=1, **kwargs):
    return forms.DecimalField(label=label, min_value=low, max_value=high,
                              decimal_places=places, max_digits=10, **kwargs)


class Calculator(forms.Form):
    height = number('Height (cm)', 90, 275)
    weight = number('Weight (kg)', 25, 450)
    context = forms.BooleanField(required=False, label='Skip BMI category',
        help_text='Select for pregnancy, eating disorders or conditions affecting body measurements.')
    waist = number('Waist (cm)', 30, 250, help_text='Measure midway between the lowest rib and the top of the hips.')
    neck = number('Neck (cm)', 15, 100)
    abdomen = number('Waist (cm)', 30, 250, help_text='Measure at the navel for the male equation or natural waist for the female equation.')
    hips = number('Hips (cm)', 30, 300, help_text='Measure at the widest point.')
    fat_percent = number('Measured body fat (%)', 1, 90, 2)
    before = number('Previous weight (kg)', 25, 450)
    age = forms.IntegerField(label='Age (years)', min_value=18, max_value=100)
    sex = forms.ChoiceField(label='Formula', choices=[('', 'Choose formula'), ('male','Male'), ('female','Female')])
    activity = forms.ChoiceField(choices=[('', 'Choose activity level'), ('1.2','Mostly seated'),
        ('1.375','Light exercise · 1–3 days/week'), ('1.55','Moderate exercise · 3–5 days/week'),
        ('1.725','Hard exercise · 6–7 days/week'), ('1.9','Very strenuous daily activity')])
    calories = forms.IntegerField(label='Daily energy (kcal)', min_value=1, max_value=20000)
    protein = number('Protein (%)', 0, 100)
    carbs = number('Carbohydrates (%)', 0, 100, help_text='The remaining percentage goes to fat.')
    rate = number('Protein target (g/kg per day)', 0, 10, 2)
    load = number('Total weight lifted (kg)', 1, 700, 2)
    reps = forms.IntegerField(label='Completed reps', min_value=1, max_value=10)
    distance = number('Distance (km)', 0, 1000, 3)
    minutes = forms.IntegerField(label='Total minutes', min_value=0, max_value=10080)
    seconds = forms.IntegerField(label='Extra seconds', min_value=0, max_value=59, initial=0)
    conversion = forms.ChoiceField(label='Convert', choices=[('in','Total inches to cm'),
        ('cm','Centimetres to feet and inches'),('kg','Kilograms to pounds'),('lb','Pounds to kilograms')])
    amount = number('Value in the starting unit', 0, 2000, 2)

    def __init__(self, key, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.key = key
        names = TOOLS[key][2].split()
        if key == 'fat':
            self.fields['hips'].required = self.is_bound and self.data.get('sex') == 'female'
            self.fields['hips'].label = 'Hips (cm, female formula only)'
        self.fields = {name:self.fields[name] for name in names}

    def clean(self):
        d = super().clean()
        if self.errors:
            return d
        if self.key == 'macros' and d['protein'] + d['carbs'] > 100:
            self.add_error('carbs','Protein and carbohydrates together cannot exceed 100%.')
        if self.key == 'pace' and (not d['distance'] or not (d['minutes'] or d['seconds'])):
            raise forms.ValidationError('Enter a positive distance and elapsed time.')
        if self.key == 'fat':
            female = d['sex'] == 'female'
            girth = d['abdomen'] - d['neck'] + (d['hips'] if female else 0)
            if girth <= 0:
                raise forms.ValidationError('Check the neck and waist measurements.')
            # The circumference equations use inches.
            g, h = log10(float(girth)/2.54), log10(float(d['height'])/2.54)
            d['estimate'] = 163.205*g-97.684*h-78.387 if female else 86.010*g-70.041*h+36.76
            if not 0 < d['estimate'] < 100:
                raise forms.ValidationError('Check the measurements and units. The estimate is outside the usable range.')
        return d

    def result(self, age):
        d, key = self.cleaned_data, self.key
        w, h = d.get('weight'), d.get('height')
        if key == 'bmi':
            bmi = w / (h/100)**2
            category = 'No adult category applied'
            if age is not None and age >= 20 and not d['context']:
                category = next(label for limit,label in [(18.5,'Underweight'),(25,'Healthy weight'),
                    (30,'Overweight'),(35,'Obesity · class 1'),(40,'Obesity · class 2'),(float('inf'),'Obesity · class 3')] if bmi < limit)
            return f'{bmi:.2f} kg/m²', category + '. Standard adult bands. South Asian adults may have increased risk at lower BMI.'
        if key == 'waist':
            return f"{d['waist']/h:.3f}", 'Waist divided by height, both in centimetres.'
        if key == 'fat':
            return f"{d['estimate']:.1f}%", 'Adult circumference estimate. Tape placement affects the result.'
        if key == 'lean':
            fat = w*d['fat_percent']/100
            return f'{w-fat:.2f} kg', f'Estimated fat mass {fat:.2f} kg. Lean mass includes organs, bone and water.'
        if key == 'change':
            delta = w-d['before']
            return f'{delta:+.1f} kg', f"{delta*100/d['before']:+.1f}% from {d['before']} kg."
        if key in ('bmr','tdee'):
            rest = 10*w + 625*h/100 - 5*d['age'] + (5 if d['sex']=='male' else -161)
            if rest <= 0:
                return 'Check inputs', 'This formula is unsuitable for these values.'
            total = float(rest)*float(d.get('activity',1))
            return f'{total:,.0f} kcal/day', 'Mifflin–St Jeor resting estimate' + (' adjusted for activity.' if key=='tdee' else '.')
        if key == 'macros':
            p,c = d['protein'],d['carbs']
            kcal = d['calories']
            return f'{p*kcal/400:.1f} g protein', f'{c*kcal/400:.1f} g carbs · {(100-p-c)*kcal/900:.1f} g fat ({100-p-c}%).'
        if key == 'protein':
            return f"{w*d['rate']:.1f} g/day", 'Based on the target entered above.'
        if key == 'strength':
            estimate = d['load'] if d['reps']==1 else d['load']*(30+d['reps'])/30
            return f'{estimate:.2f} kg', 'Estimated one-rep maximum using Epley. This is not a suggested training load.'
        if key == 'heart':
            return f"{220-d['age']} bpm", 'Age-based estimate only. This is not a target heart rate.'
        if key == 'pace':
            duration = d['minutes']*60+d['seconds']
            m,s = divmod(round(duration/d['distance']),60)
            return f'{m}:{s:02d} min/km', f"{d['distance']*3600/duration:.2f} km/h average speed."
        value = float(d['amount'])
        ft,tenths = divmod(round(value/2.54*10),120)
        return {'cm':f'{ft} ft {tenths/10:.1f} in','in':f'{value*2.54:.2f} cm',
                'kg':f'{value/0.45359237:.2f} lb','lb':f'{value*0.45359237:.2f} kg'}[d['conversion']], 'Converted measurement'


@allowed('view_measurement')
@require_http_methods(['GET','POST'])
def body_calculators(request):
    params = request.GET
    query = params.get('q','').strip()[:120]
    section = 'spt' if params.get('section')=='spt' else 'normal'
    batch = params.get('batch','')
    status = params.get('status','')
    filters = dict(q=query,section=section,batch=batch,status=status)
    people = Member.objects.filter(Member.registered,archived=False)
    selected = params.get('member')
    context = dict(filters)
    if not selected:
        if request.method=='POST':
            raise Http404
        people = people.filter(section=section)
        if query:
            match = Q(name__icontains=query) | Q(phone__icontains=query)
            digits = query.lstrip('#')
            if digits.isdecimal() and len(digits)<=10:
                match |= Q(member_number=int(digits))
            people = people.filter(match)
        if batch in ('morning','evening'):
            people = people.filter(batch=batch)
        people = with_package_status(people).annotate(list_active=Q(pk__in=active_member_ids(timezone.localdate())))
        if status in ('active','inactive','none'):
            people = people.filter(list_active=status=='active',list_has_package=status!='none')
        rows = Paginator(people.order_by('-member_number'),25).get_page(params.get('page'))
        context.update(rows=rows,filter_query=urlencode(filters),back=urlencode(dict(filters,page=rows.number)))
    else:
        if not selected.isdecimal() or len(selected)>18:
            raise Http404
        member = get_object_or_404(people,pk=int(selected))
        filters.update(page=params.get('page','1'),section=member.section)
        key = params.get('tool','')
        if key and key not in TOOLS or request.method=='POST' and not key:
            raise Http404
        context.update(member=member,groups=GROUPS,back=urlencode(filters),profile=urlencode(dict(filters,member=member.pk)))
        if key:
            today = timezone.localdate()
            age = None
            if member.dob:
                age = today.year-member.dob.year-((today.month,today.day)<(member.dob.month,member.dob.day))
            valid = member.measurements.filter(is_incorrect=False,day__lte=today).order_by('-day','-created_at','-pk')
            records = list(valid[:2])
            last = records[0] if records else None
            height = valid.filter(height_cm__isnull=False).first()
            initial = dict(height=height.height_cm if height else member.height_cm,
                weight=last.weight_kg if last else member.weight_kg,waist=last.waist_cm if last else None,
                before=records[1].weight_kg if len(records)>1 else None,
                neck=last.neck_cm if last else None,hips=last.hips_cm if last else None,
                sex=member.gender,age=age)
            form = Calculator(key, request.POST if request.method=='POST' else None, initial=initial)
            if key in ('bmi', 'waist'):
                if age is None:
                    form.fields['age'] = forms.IntegerField(label='Age (years, optional for adult ranges)', required=False, min_value=1, max_value=120)
                if key == 'waist':
                    form.fields['weight'] = number('Weight (kg, optional for adult ranges)', 25, 450, required=False)
                    form.fields['context'] = forms.BooleanField(required=False, label='Skip waist category')
            result = None
            if form.is_bound and form.is_valid():
                from .body_report import download, report
                age = form.cleaned_data.get('age', age)
                result = form.result(age)
                details = report(form, age, member, result, TOOLS[key][0])
                if request.POST.get('download') == 'pdf':
                    return download(details, member)
                context.update(report=details, submitted=[(name, request.POST[name]) for name in form.fields if name in request.POST])
            context.update(form=form,result=result,key=key,tool=TOOLS[key][0],latest=last,previous=records[1] if len(records)>1 else None)
    response = page(request,'body_calculators.html','Body calculators',**context)
    response['Cache-Control']='private, no-store'
    return response
