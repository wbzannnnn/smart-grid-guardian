import unittest
from reports import generate_audit_report_pdf, generate_operation_ticket_pdf


class ReportTests(unittest.TestCase):
    def test_audit_unicode_markup_and_long_content(self):
        report = generate_audit_report_pdf(
            {'command': '核对设备 <101> & 线路状态。' * 200, 'ticket_no': 'T-test',
             'operator': '测试操作员', 'station_name': '测试电站'},
            {'decision_parsed': {'decision': 'DENY', 'risk_level': 'HIGH', 'confidence': 0,
                                 'violations': '<未验电>', 'measures': '核对 A & B'},
             'auditor': '结果 <待确认>\n人工复核', 'decision': '拒绝执行'})
        self.assertTrue(report.startswith(b'%PDF-'))

    def test_ticket_list_steps_and_long_rows(self):
        report = generate_operation_ticket_pdf({'ticket_no': 'T-<001>', 'command': '检修操作',
            'steps': [{'operation': '核对设备名称和编号。' * 200}, {'description': '确认状态'}]})
        self.assertTrue(report.startswith(b'%PDF-'))


if __name__ == '__main__':
    unittest.main()
