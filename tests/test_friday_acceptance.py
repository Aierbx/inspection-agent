import unittest
from types import SimpleNamespace

from scripts.friday_acceptance import prompt_override, acceptance_summary


class FridayAcceptanceTests(unittest.TestCase):
    def test_prompt_is_restored_even_if_live_run_raises(self):
        module = SimpleNamespace(REPORT_SYSTEM_PROMPT='production')
        with self.assertRaises(RuntimeError):
            with prompt_override(module,'broken'):
                self.assertEqual(module.REPORT_SYSTEM_PROMPT,'broken')
                raise RuntimeError('upstream timeout')
        self.assertEqual(module.REPORT_SYSTEM_PROMPT,'production')

    def test_acceptance_requires_nine_distinct_green_cases_and_real_fault_drop(self):
        rows = [{'case_id':f'bc-{i:03}','result':'pass'} for i in range(1,10)]
        good = {'results':rows,'summary':{'pass_rate':1}}
        bad = {'results':[{'case_id':'bc-002','result':'fail'}],'summary':{'pass_rate':0}}
        self.assertTrue(acceptance_summary(good,bad,good)['passed'])
        self.assertFalse(acceptance_summary(good,good,good)['passed'])
        short = {'results':rows[:-1],'summary':{'pass_rate':1}}
        self.assertFalse(acceptance_summary(short,bad,good)['passed'])


if __name__=='__main__':
    unittest.main()
