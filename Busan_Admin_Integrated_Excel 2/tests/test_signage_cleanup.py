"""Footer removal preserves signage data and startup opens only the admin."""
import copy
from pathlib import Path
import sys,unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'busan_restroom_dashboard'))
sys.path.insert(0,str(ROOT))
from core import DEFAULTS,ROOMS
from views import signage,live_signage
from start_all import open_start_page


class SignageCleanup(unittest.TestCase):
    def test_snapshot_removes_footer_but_keeps_card_information(self):
        body=signage({room:[] for room in ROOMS},'north',0,copy.deepcopy(DEFAULTS))
        self.assertNotIn('sign-total-',body)
        for room in ROOMS:
            for field in ('state','wait','outside','queue'):
                self.assertIn('id="sign-'+field+'-'+room+'"',body)
        self.assertIn('예상 소요시간 · 도보 포함',body)

    def test_live_templates_also_remove_footer(self):
        body=live_signage({room:[] for room in ROOMS},'north',{},copy.deepcopy(DEFAULTS))
        self.assertNotIn('sign-total-',body)
        self.assertNotIn('<footer>',body)
        self.assertIn('countsPanel(r,d.display_values||vals[r])',body)
        self.assertIn('signage-card-spacing',body)

    def test_only_admin_opens_automatically(self):
        with patch('start_all.webbrowser.open_new_tab',return_value=True) as opened:
            self.assertTrue(open_start_page(8501))
        opened.assert_called_once_with('http://localhost:8501')


if __name__=='__main__':unittest.main()
