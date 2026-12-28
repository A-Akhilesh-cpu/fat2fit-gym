from django.contrib.auth.backends import ModelBackend

# Existing staff keep their assigned capabilities until the owner edits their account.
LEGACY = {
    'operate_members': ('view_member', 'add_member', 'change_member', 'view_dietplan', 'view_feedback', 'add_feedback', 'view_gymholiday'),
    'operate_leads': ('view_lead', 'add_lead', 'change_lead'),
    'receive_payments': ('add_payment','add_membership'),
    'view_finance': ('view_payment','view_membership'),
}
LABELS = {
    'view_member':'View members', 'add_member':'Register members', 'change_member':'Update member photos',
    'view_lead':'View leads', 'add_lead':'Add leads', 'change_lead':'Edit leads', 'delete_lead':'Delete leads (requires View leads)',
    'add_membership':'Assign packages', 'add_payment':'Receive payments', 'record_attendance':'Record attendance',
    'view_payment':'View collections', 'view_membership':'View dues', 'view_dietplan':'Manage diet plans',
    'view_feedback':'View feedback','add_feedback':'Record feedback','view_gymholiday':'View gym calendar',
}

from .section_permissions import SECTION_LABELS
# Staff access provisions these switches on demand, without changing the backup schema.
STAFF_SWITCHES = {
    **SECTION_LABELS,
    'assign_pt_trainer': 'Assign personal trainer (PT / SPT)',
    'backdate_membership': 'Allow backdated memberships (requires Assign packages)',
    'edit_member_details': 'Edit member details (requires profile access)',
    'convert_old_client': 'Convert to member (Old clients, requires View members)',
}
LABELS.update(STAFF_SWITCHES)
LABELS.update({
    'view_measurement': 'Body calculators', 'view_sptvisit': 'Super Personal Training',
    'add_sptvisit': 'Record SPT sessions', 'view_trainer': 'Trainer directory',
    'view_plan': 'Plan catalogue', 'view_attendance': 'View member attendance',
    'record_attendance': 'Record member attendance',
})

class StaffBackend(ModelBackend):
    def get_all_permissions(self, user_obj, obj=None):
        permissions = super().get_all_permissions(user_obj, obj)
        expanded = set(permissions)
        for old, current in LEGACY.items():
            if 'gym.' + old in permissions:
                expanded.update('gym.' + code for code in current)
        return expanded
