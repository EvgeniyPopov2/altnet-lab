"""Pure scope and metric controls; native experiment is separately explicit."""
import ast
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import native as n
import numpy as np


class Controls(unittest.TestCase):
    def test_exact_only_encoder_option(self):
        path=Path(__file__).resolve().parents[2]/'browser/tor-browser/linux/air_capture.py'
        raw=path.read_bytes()
        changed=n.changed_source(raw)
        self.assertEqual(changed.replace(n.REPLACEMENT,n.ANCHOR),raw.decode('utf-8'))
        self.assertEqual(changed.count('"max-intra-rate":"300"'),1)

    def test_changed_product_rejected(self):
        path=Path(__file__).resolve().parents[2]/'browser/tor-browser/linux/air_capture.py'
        with self.assertRaises(ValueError):n.changed_source(path.read_bytes()+b'\n# mutation\n')

    def test_unrelated_native_scope_mutation_rejected(self):
        path=Path(__file__).resolve().parents[2]/'browser/tor-browser/linux/air_capture.py'
        with patch.object(n,'REPLACEMENT',n.REPLACEMENT.replace('str(rate)','str(rate//2)')):
            with self.assertRaises(ValueError):n.changed_source(path.read_bytes())

    def test_psnr_exact_and_known_error(self):
        a=np.full((16,16),100,dtype=np.uint8)
        self.assertIsNone(n.psnr(a,a))
        self.assertAlmostEqual(n.psnr(a,a+10),20*math.log10(25.5),12)
        with self.assertRaises(ValueError):n.psnr(a,a[:8])

    def test_ssim_constant_known_and_identical(self):
        a=np.full((16,16),100,dtype=np.uint8)
        self.assertEqual(n.ssim_y(a,a,lambda x:x),1)
        expected=(2*100*110+6.5025)/(100**2+110**2+6.5025)
        self.assertAlmostEqual(n.ssim_y(a,a+10,lambda x:x),expected,12)

    def test_ssim_shape_and_nonfinite_rejected(self):
        a=np.zeros((16,16))
        for b in (a[:8],np.full_like(a,np.nan)):
            with self.assertRaises(ValueError):n.ssim_y(a,b,lambda x:x)

    def test_summary_keeps_first_separate_and_exact_null(self):
        rows=[{'bytes':10,'key':False,'encodeMs':1,'psnrYDb':None,'psnrYuvDb':None,'ssimY':1},
              {'bytes':20,'key':True,'encodeMs':2,'psnrYDb':30,'psnrYuvDb':32,'ssimY':.8}]
        result=n.summarize(rows)
        self.assertEqual(result['bytes'],30)
        self.assertEqual(result['keys'],1)
        self.assertEqual(result['psnrYMinDb'],30)
        self.assertAlmostEqual(result['ssimYMean'],.9)
        with self.assertRaises(ValueError):n.summarize([])

    def test_fixed_pair_no_quality_claim(self):
        source=Path(n.__file__).read_text(encoding='utf-8')
        tree=ast.parse(source,feature_version=(3,10))
        self.assertEqual(n.PERCENT,300)
        self.assertEqual(n.COUNT,66)
        self.assertIn("'productAccepted':False",source)
        self.assertIn("'pictureQualityAccepted':False",source)
        self.assertIn("('baseline','max-intra-300')",source)
        self.assertFalse(any(isinstance(x,ast.Call) and isinstance(x.func,ast.Attribute) and x.func.attr in ('setsockopt','connect') for x in ast.walk(tree)))


if __name__=='__main__':unittest.main()
