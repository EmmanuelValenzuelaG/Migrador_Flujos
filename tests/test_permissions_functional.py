"""Contratos de copia de permisos con dobles de Tableau, sin conexiones externas."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch
import tableauserverclient as TSC
from migrador import permissions as p, permission_metadata as metadata

class PermissionFunctionalTests(unittest.TestCase):
    def setUp(self):
        self.source = TSC.UserItem('Origen', 'Viewer')
        self.source._id = 'source'
        self.target = TSC.UserItem('Destino', 'Viewer')
        self.target._id = 'target'
        self.server = Mock()
        self.group = NS(id='group', name='Grupo')
        self.endpoint = Mock()
        self.item = NS(id='item', name='Libro')
        self.row = {'type':'libro','label':'Libro','id':'item','name':'Libro','caps':{'Read':'Allow'},
                    'caps_list':['Ver: Permitir'],'grantees':set(),'_item':self.item,'_ep':self.endpoint}
        self.patches = [patch.object(p,'tableau_client',return_value=self.server),
                        patch.object(p.TSC,'Pager',return_value=[self.source,self.target]),
                        patch.object(p,'_scan_source_perms',return_value=[self.row]),
                        patch.object(p,'_perm_audit'), patch.object(p,'_tech_log')]
        for item in self.patches:item.start();self.addCleanup(item.stop)
        p._SCAN_FAILURES.clear()

    def apply(self, **kw):
        return p.perm_apply('dest','source',['target'],copy_groups=False,**kw)

    def test_explicit_permission_success(self):
        r=self.apply();self.assertEqual(r['state'],'COMPLETED');self.assertEqual(r['added'],1)
        self.endpoint.update_permissions.assert_called_once()

    def test_existing_grantee_skipped(self):
        self.row['grantees']={'target'}
        r=self.apply();self.assertEqual(r['skipped'],1);self.endpoint.update_permissions.assert_not_called()

    def test_failed_resource_reported(self):
        self.endpoint.update_permissions.side_effect=ValueError('invalid')
        r=self.apply();self.assertEqual(r['state'],'FAILED');self.assertEqual(r['errors'],1)
        self.assertEqual(r['failures'][0]['id'],'item')

    def test_retry_filters_resource_ids(self):
        r=self.apply(only_ids=['different']);self.assertEqual(r['added'],0);self.endpoint.update_permissions.assert_not_called()

    def test_retry_existing_grantee_can_reapply_failed_rule(self):
        self.row['grantees']={'target'}
        self.assertEqual(self.apply(only_ids=['item'])['added'],1)

    def test_scan_failure_visible_in_result(self):
        p._SCAN_FAILURES[('dest','source')]=[{'kind':'PERMISSION_ERROR','name':'No leído'}]
        r=self.apply();self.assertEqual(r['state'],'COMPLETED_WITH_WARNINGS');self.assertEqual(r['errors'],1)

    def test_unknown_source_rejected(self):
        self.assertFalse(p.perm_apply('dest','missing',['target'],copy_groups=False)['ok'])

    def test_unknown_target_rejected(self):
        self.assertFalse(p.perm_apply('dest','source',['missing'],copy_groups=False)['ok'])

    def test_mixed_invalid_target_reported(self):
        r=p.perm_apply('dest','source',['target','missing'],copy_groups=False)
        self.assertEqual(r['state'],'COMPLETED_WITH_WARNINGS');self.assertEqual(r['errors'],1)

    def test_group_copy_without_new_content_rules(self):
        with patch.object(p,'_scan_source_perms',return_value=[]):
            def groups(user):user._groups=lambda: [self.group] if user.id=='source' else []
            self.server.users.populate_groups.side_effect=groups
            r=p.perm_apply('dest','source',['target'],copy_groups=True)
            self.assertEqual(r['groups'],1);self.server.groups.add_user.assert_called_once_with(self.group,'target')

    def test_group_failure_does_not_mask_result(self):
        self.server.users.populate_groups.side_effect=RuntimeError('no group access')
        self.assertEqual(p.perm_apply('dest','source',['target'])['state'],'COMPLETED_WITH_WARNINGS')

    def test_preview_does_not_write(self):
        self.server.users.populate_groups.side_effect=lambda user:setattr(user,'_groups',lambda:[])
        r=p.perm_preview('dest','source',['target']);self.assertEqual(r['new'],1)
        self.endpoint.update_permissions.assert_not_called()

    def test_extras_restore_permissions_description_and_add_viewer(self):
        old=TSC.PermissionsRule(self.source,{'Read':'Allow'})
        with patch.object(metadata,'_set_description_rest') as description:
            messages=metadata._apply_prod_extras(self.server,self.endpoint,self.item,'new',['target'],{'description':'old','rules':[old]})
        self.assertEqual(description.call_args.args[2],'old\nnew')
        self.assertEqual(self.endpoint.update_permissions.call_count,2)
        self.assertTrue(any(kind=='success' for kind,_ in messages))

    def test_extras_failed_permission_restore_emits_warning(self):
        self.endpoint.update_permissions.side_effect=RuntimeError('failed')
        rule=TSC.PermissionsRule(self.source,{'Read':'Allow'})
        r=metadata._apply_prod_extras(self.server,self.endpoint,self.item,'',[],{'rules':[rule]})
        self.assertTrue(any(kind=='warning' for kind,_ in r))

if __name__=='__main__':unittest.main()
