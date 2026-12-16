"""Scientific record invariants: warnings must never mask numeric outputs."""
import unittest
from dataclasses import replace
import numpy as np
from pl1 import fit, iss_result

class KeepReturnsTest(unittest.TestCase):
    def test_native_advisories_preserve_solved_counts(self):
        cfg=fit.FitConfig(dt_ns=.1, start=0, stop=80, components=2, min_counts=0)
        grid=fit._grid(cfg,80)
        out=fit._empty(4,2)
        # close pair, optimizer did not converge, zero/nonfinite info, nonfinite parameters.
        tt=np.array([[2.,2.01],[2.,5.],[3.,6.],[np.nan,7.]])
        a=np.column_stack((np.full(4,100.),np.full(4,20.)))
        with np.errstate(divide='ignore',invalid='ignore'):
            th=np.log(np.column_stack([a,tt,np.ones(4)]))
        cov=np.tile(np.eye(grid.p),(4,1,1));cov[2,:]=np.nan
        row=np.column_stack([th,np.ones(4),[1.,0.,1.,1.],cov.reshape(4,-1),np.ones(4)])
        with np.errstate(invalid='ignore',over='ignore'):
            fit._record(out,np.arange(4),row,grid,cfg)
        np.testing.assert_array_equal(out["valid"],[True,True,True,False])
        np.testing.assert_array_equal(out["status"],[5,6,5,7])
        np.testing.assert_allclose(out["tau_1"][:3],[2,2,3])
        self.assertTrue(np.isnan(out["tau_se_1"][2]))
        self.assertTrue(np.isnan(out["tau_int"][3]))
    def test_flat_input_is_sent_to_solver(self):
        n=80;cfg=fit.FitConfig(dt_ns=.2,start=0,stop=n,components=1,min_counts=0,backend='cpu')
        a=np.vstack([np.full(n,2),np.zeros(n),np.full(n,2)])
        a[2,-1]=20
        result=fit.fit_map(a,cfg).maps
        np.testing.assert_array_equal(result["valid"],[True,False,True])
        self.assertEqual(result["status"][1],1)
    def test_iss_diagnostics_never_mask_measurement(self):
        cfg=fit.FitConfig(dt_ns=.1,start=8,stop=80,rebin=4,components=2,loss='measured_wls')
        grid=fit._grid(cfg,256)
        m=len(grid.left);rec=iss_result.Snapshot((2,2),cfg,grid,64,"hash")
        req=np.ones((4,69)); pk=np.array([4,4,4,4])
        rec.screen(0,req[:,5:],np.ones(4,int),{})
        params=np.array([[1.,0.,2.,2.01,3.,0.,1.,0.],[1.,-.25,2.,4.,3.,.8,.7,.3],
                         [1.,1.,2.,4.,3.,3.,.5,.5],[np.nan]*8])
        pred=np.full((4,m),11.125);pred[3,:]=np.nan
        err=np.full((4,m),-2.125);err[3,:]=np.nan
        rec.record(np.arange(4),req,pk,(['ConvergedOnEpsF','OtherReason','ConvergedOnEpsX','InvocationError'],np.arange(4),np.column_stack([params,pred,err])))
        maps,raw=rec.freeze();raw=raw['arrays']
        np.testing.assert_array_equal(maps.maps['valid'].ravel(),[True,True,True,False])
        np.testing.assert_array_equal(raw['model'].reshape(4,m),pred)
        np.testing.assert_array_equal(raw['residual'].reshape(4,m),err)
        np.testing.assert_array_equal(raw['amp'].reshape(4,2),params[:,4:6])
        self.assertEqual(maps.maps['amp_2'][0,0],0.)
        self.assertEqual(maps.maps['background'][0,1],-.0625)
        self.assertGreater(raw['model_replay_error'][1,0],1.e-8)
        self.assertTrue(np.isfinite(maps.maps['tau_int'][1,0]))
    def test_default_minimum_not_50(self):
        self.assertEqual(fit.FitConfig(dt_ns=.1).min_counts,0)
    def test_numeric_export_ignores_display_normalization(self):
        import tempfile
        from pathlib import Path
        from pl1.workspace import Workspace
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            w=Workspace(out)
            state=w.description()
            payload=dict(epoch=state['epoch'], rev=state['rev'], key='intensity',
                format='csv', view=dict(normalized=True,vmin=40,vmax=50,cmap='inferno'))
            src=w._array('intensity').copy()
            file=w.export(payload,out)
            np.testing.assert_array_equal(np.loadtxt(file,delimiter=','),src)
            file2=w.export(payload|dict(numeric_normalized=True),out)
            self.assertNotEqual(file,file2)
            a=np.loadtxt(file2,delimiter=',')
            self.assertEqual(np.nanmax(a),1.)
            self.assertEqual(np.nanmin(a),0.)
