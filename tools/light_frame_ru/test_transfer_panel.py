# SPDX-License-Identifier: AGPL-3.0-only
from decimal import Decimal
import csv
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TOOL = Path(__file__).with_name('transfer_panel.py')
BASE = {
    'schema':'ocd.light_frame_ru.transfer.v1','units':'mm','panel_id':'TEST-01',
    'boards':[
        dict(id='Стойка 01',role='stud',origin_mm=['-0.123',0,50],size_mm=[50,150,'2900.5'],grain_axis='z'),
        dict(id='Стойка 02',role='stud',origin_mm=['49.877',0,50],size_mm=[50,150,'2900.5'],grain_axis='z'),
        dict(id='Перемычка',role='header_flat',origin_mm=[300,0,2100],size_mm=['831.02',150,50],grain_axis='x')
    ],
    'openings':[dict(id='D01', origin_mm=[300,0,0],size_mm=['831.02',150,2100])]
}

class TransferTests(unittest.TestCase):
    def run_case(self, data, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp)/'input.json', Path(tmp)/'result'
            src.write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')
            p = subprocess.run([sys.executable,str(TOOL),'--input',str(src),'--out',str(dst),*extra],
                               capture_output=True,text=True,check=False)
            return p, ({x.name:x.read_text(encoding='utf-8') for x in dst.iterdir()} if dst.exists() else None)

    def test_exact_coordinates_keep_flat_header_and_source_ids(self):
        p, files = self.run_case(BASE)
        self.assertEqual(p.returncode,0,p.stderr)
        d=json.loads(files['transfer_report.json'])
        self.assertFalse(d['construction_ready'])
        self.assertEqual([x['id'] for x in d['boards']],['Стойка 01','Стойка 02','Перемычка'])
        self.assertEqual(d['boards'][0]['origin_mm'][0],'-0.123')
        self.assertEqual(d['boards'][2]['size_mm'],['831.02','150','50'])
        self.assertEqual(d['face_contacts'],1)
        self.assertIn('vec3(0.024877, 0.075, 0.05)',files['transfer_preview.lua'])
        rows=list(csv.DictReader(io.StringIO(files['transfer_preview.csv'])))
        self.assertEqual(rows[2]['length_mm'],'831.02')

    def test_native_verification_rejects_rounding(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp)/'input.json', Path(tmp)/'result'
            src.write_text(json.dumps(BASE,ensure_ascii=False),encoding='utf-8')
            subprocess.run([sys.executable,str(TOOL),'--input',str(src),'--out',str(dst)],check=True)
            model=Path(tmp)/'native.obj'
            model.write_text("o AF_TRANSFER_0001_50x150\nv 0 0 0\n",encoding="utf-8")
            p=subprocess.run([sys.executable,str(TOOL),'--verify-report',
                str(dst/'transfer_report.json'),'--obj',str(model)],capture_output=True,text=True)
            self.assertEqual(p.returncode,2,p.stderr)
            self.assertIn("native model",p.stderr)

    def test_overlap_and_obstructed_opening_do_not_write_output(self):
        for i,axis,value,needle in [(1,0,'49.876','overlap'),(2,2,2099,'opening')]:
            data=json.loads(json.dumps(BASE))
            data['boards'][i]['origin_mm'][axis]=value
            p, files=self.run_case(data)
            self.assertEqual(p.returncode,2,p.stderr)
            self.assertIn(needle,p.stderr)
            self.assertIsNone(files)

    def test_duplicate_excess_precision_rotation_and_release_are_rejected(self):
        for case in range(5):
            data=json.loads(json.dumps(BASE))
            extra=[]
            if case==0: data['boards'][1]['id']=data['boards'][0]['id']
            if case==1: data['boards'][0]['origin_mm'][0]='-0.1234'
            if case==2: data['boards'][0]['rotation']=15
            if case==3: extra=['--require-construction-ready']
            if case==4: data['boards'][0]['origin_mm'][0]=True
            p, files=self.run_case(data,*extra)
            self.assertEqual(p.returncode,2,p.stderr)
            self.assertIsNone(files)
