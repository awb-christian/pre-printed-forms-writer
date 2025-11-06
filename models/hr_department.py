# -*- coding: utf-8 -*-

from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError


class HrDepartment(models.Model):
    _inherit = ['hr.department', 'mail.thread', 'mail.activity.mixin']

    approver_ids = fields.Many2many(
        'res.users',
        'hr_department_approver_rel',
        'department_id',
        'user_id',
        string='Approvers',
        help='Users who can approve changes to this department. Typically HR Managers or designated approvers.'
    )

    approval_required = fields.Boolean(
        string='Approval Required',
        default=False,
        help='If checked, changes to this department require approval'
    )

    approval_state = fields.Selection([
        ('draft', 'Draft'),
        ('pending_approval', 'Pending Approval'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected')
    ], string='Approval State', default='approved', readonly=True, tracking=True)

    modified_by = fields.Many2one(
        'res.users',
        string='Modified By',
        readonly=True,
        compute='_compute_modified_info',
        store=True
    )

    modified_date = fields.Datetime(
        string='Modified Date',
        readonly=True,
        compute='_compute_modified_info',
        store=True
    )

    pending_changes = fields.Text(
        string='Pending Changes',
        readonly=True,
        help='Summary of changes pending approval'
    )

    @api.depends('write_date', 'write_uid')
    def _compute_modified_info(self):
        for record in self:
            record.modified_date = record.write_date
            record.modified_by = record.write_uid

    @api.model
    def create(self, vals):
        if self.env.user.has_group('hr.group_hr_manager'):
            vals['approval_state'] = 'approved'
        else:
            if vals.get('approval_required', False):
                vals['approval_state'] = 'pending_approval'
            else:
                vals['approval_state'] = 'approved'
        return super(HrDepartment, self).create(vals)

    def write(self, vals):
        self._validate_department_changes(vals)
        
        needs_approval = False
        if not self.env.user.has_group('hr.group_hr_manager'):
            for dept in self:
                if dept.approval_required:
                    needs_approval = True
                    changes = dept._get_changes_summary(vals)
                    if changes:
                        vals.setdefault('pending_changes', changes)
                        vals.setdefault('approval_state', 'pending_approval')
        
        result = super(HrDepartment, self).write(vals)
        
        if result and not needs_approval:
            for dept in self:
                if not dept.approval_required or dept.approval_state != 'pending_approval':
                    dept.write({'approval_state': 'approved'})
        
        return result

    def _get_changes_summary(self, vals):
        changes = []
        field_labels = {
            'name': _('Department Name'),
            'parent_id': _('Parent Department'),
            'manager_id': _('Manager'),
            'approver_ids': _('Approvers'),
        }
        
        for field, value in vals.items():
            if field in field_labels:
                old_value = self[field] if field in self._fields else ''
                if field == 'parent_id':
                    old_value = self.parent_id.name if self.parent_id else _('None')
                    new_value = self.env['hr.department'].browse(value).name if value else _('None')
                elif field == 'manager_id':
                    old_value = self.manager_id.name if self.manager_id else _('None')
                    new_value = self.env['hr.employee'].browse(value).name if value else _('None')
                elif field == 'approver_ids':
                    old_value = ', '.join(self.approver_ids.mapped('name')) if self.approver_ids else _('None')
                    new_value = ', '.join(self.env['res.users'].browse(value[0][2] if value and value[0] else []).mapped('name')) if value else _('None')
                else:
                    new_value = value
                
                changes.append(_('%s: %s → %s') % (field_labels.get(field, field), old_value, new_value))
        
        return '\n'.join(changes) if changes else _('No changes')

    def _validate_department_changes(self, vals):
        for record in self:
            if 'parent_id' in vals and vals['parent_id']:
                parent = self.env['hr.department'].browse(vals['parent_id'])
                if parent.id == record.id:
                    raise ValidationError(_('A department cannot be its own parent.'))
                
                if record.child_ids:
                    descendant_ids = record._get_all_descendant_ids()
                    if parent.id in descendant_ids:
                        raise ValidationError(_('Cannot set parent department: would create a circular hierarchy.'))
                    
                    if record.id in parent._get_parent_ids():
                        raise ValidationError(_('Cannot set parent department: would create a circular hierarchy.'))
            
            if 'manager_id' in vals and vals['manager_id']:
                manager = self.env['hr.employee'].browse(vals['manager_id'])
                if manager.department_id and manager.department_id.id != record.id:
                    if not self.env.user.has_group('hr.group_hr_manager'):
                        raise ValidationError(_(
                            'The selected manager belongs to a different department. '
                            'Only HR Managers can assign managers from other departments.'
                        ))

    def action_submit_for_approval(self):
        if not self.approval_required:
            raise UserError(_('This department does not require approval.'))
        
        if self.approval_state != 'draft':
            raise UserError(_('Only draft changes can be submitted for approval.'))
        
        self.write({'approval_state': 'pending_approval'})
        return True

    def action_approve_changes(self):
        if not self._can_approve():
            raise UserError(_('You do not have permission to approve changes to this department.'))
        
        if self.approval_state != 'pending_approval':
            raise UserError(_('Only pending changes can be approved.'))
        
        self.write({
            'approval_state': 'approved',
            'pending_changes': False
        })
        return True

    def action_reject_changes(self):
        if not self._can_approve():
            raise UserError(_('You do not have permission to reject changes to this department.'))
        
        if self.approval_state != 'pending_approval':
            raise UserError(_('Only pending changes can be rejected.'))
        
        self.write({
            'approval_state': 'rejected',
            'pending_changes': False
        })
        return True

    def action_reset_to_draft(self):
        if not self.env.user.has_group('hr.group_hr_manager'):
            raise UserError(_('Only HR Managers can reset changes to draft.'))
        
        self.write({
            'approval_state': 'draft',
            'pending_changes': False
        })
        return True

    def _can_approve(self):
        if self.env.user.has_group('hr.group_hr_manager'):
            return True
        if self.approver_ids and self.env.user in self.approver_ids:
            return True
        return False

    def _get_parent_ids(self):
        parent_ids = []
        current = self
        while current.parent_id:
            parent_ids.append(current.parent_id.id)
            current = current.parent_id
        return parent_ids

    def _get_all_descendant_ids(self):
        descendant_ids = []
        for child in self.child_ids:
            descendant_ids.append(child.id)
            descendant_ids.extend(child._get_all_descendant_ids())
        return descendant_ids
