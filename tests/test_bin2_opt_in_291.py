from pathlib import Path
import tempfile, subprocess,sys,unittest
import numpy as np

class Bin2OptIn(unittest.TestCase):
    def test_help_is_available_without_profile(self):
        r=subprocess.run([sys.executable,"-m","pl1","bin2-calibration","--help"],capture_output=True,
                         encoding="utf-8",check=True)
        self.assertIn("separate from fitting",r.stdout)

    def test_training_does_not_read_held_out_pixels(self):
        from pl1_bin2.cal_profile import masks
        from pl1_bin2.calibrate import labels_only, read_train_labels
        from PIL import Image
        with tempfile.TemporaryDirectory() as t:
            r=Path(t);x=np.arange(1,1601).reshape((40,40))
            Image.fromarray(x.astype("float32")).save(r/"old.tif")
            out=r/"labels.npz"
            labels_only(r/"old.tif",out,"historical_3m_TIFF_label")
            y,_=read_train_labels(out)
            train,_,_,d=masks()
            np.testing.assert_array_equal(y[train],x[train])
            self.assertTrue(np.isnan(y[~train]).all())
            self.assertEqual(d["raw_pixel_overlap"],0)

    def test_user_must_load_a_local_acquisition_profile(self):
        from pl1_bin2.acquisition_guard import check_profile
        with self.assertRaisesRegex(ValueError,"Explicit local"):
            check_profile()

    def test_bin2_bounds_and_opt_in_apply_signature(self):
        from pl1_bin2.bin2_recovery import clipped_bin
        from pl1_bin2.independent_cal import apply_analysis
        import inspect
        x=np.ones((6,6,64),dtype="uint16")
        cube,area=clipped_bin(x,2)
        self.assertEqual(area[0,0],9)
        self.assertEqual(area[2,2],25)
        np.testing.assert_array_equal(cube.sum(-1),area.astype("int64")*64)
        self.assertNotIn("reference",inspect.signature(apply_analysis).parameters)
