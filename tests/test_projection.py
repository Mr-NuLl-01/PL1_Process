"""A native micro-time axis is not the endpoint-labelled comparison axis."""
from dataclasses import replace

import numpy as np
import pytest

from pl1 import fit, projection


@pytest.mark.parametrize("rebin", [1, 2, 3, 8])
def test_projection_against_explicit_native_groups_and_endpoint_tac(rebin):
    n, start, dt = 360, 48, .142
    a = np.array([147., 51., 22.])
    tau = np.array([1.4, 7., 14.])
    model = a[:,None] * np.exp(-(np.arange(n)-start)*dt/tau[:,None])
    # At ADC origin, the grouped amplitudes include all samples 0..r-1.
    grouped = model.reshape(3,-1,rebin).sum(2)
    t_display = np.linspace(0, n*dt, n//rebin)
    tau_display = (t_display[1]-t_display[0])/np.log(grouped[:,0]/grouped[:,1])
    target = grouped[:,0]@tau_display**2/(grouped[:,0]@tau_display)
    val, span, grad = projection._project(a,tau,start=start,rebin=rebin,dt_ns=dt,n_bins=n)
    np.testing.assert_allclose(val,target,rtol=2e-12)
    assert 0 < span < 10.
    # A grouped trace with its own inclusive X already has the adjusted dt.
    from_txt = projection.export_projection(grouped[:,start//rebin],tau_display,
        start=start//rebin,rebin=1,dt_ns=t_display[1],n_bins=n//rebin,label_axis=True)
    np.testing.assert_allclose(from_txt,[val,span],rtol=2e-12)
    # Central differences taken in solver coordinates, before component sort.
    theta = np.log(np.r_[a,tau])
    def value(th):
        return projection.export_projection(*np.split(np.exp(th),2),start=start,rebin=rebin,
                                            dt_ns=dt,n_bins=n)[0]
    empirical = [(value(theta+e)-value(theta-e))/2.e-5 for e in np.eye(6)*1.e-5]
    np.testing.assert_allclose(empirical,grad,atol=3.e-9,rtol=1.e-7)


def test_numerical_stability_when_extrapolating_thousands_of_decades():
    a = [[1e-30, 2., 3.], [1., 0., np.nan], [np.nan]*3]
    tau = [[.02,3.,8.], [9.,np.nan,np.nan], [np.nan]*3]
    out, leverage, grad = projection._project(a,tau,start=1800,rebin=2,dt_ns=.3,n_bins=2048)
    np.testing.assert_allclose(out[:2], np.array([.02,9.])*2048/2046)
    assert leverage[0] > 1000 and leverage[1] == 0.
    assert np.isnan(out[2]) and np.isnan(leverage[2])
    assert np.isfinite(grad[:2]).all()


@pytest.mark.parametrize("vary", [{"rebin":3},{"start":13},{"stop":79},{"rebin":0}])
def test_comparison_requires_complete_aligned_groups(vary):
    with pytest.raises(ValueError):
        projection.validate_axis(**dict(dict(start=12,stop=80,rebin=4,n_bins=160), **vary))


@pytest.mark.parametrize("wls", [True,False])
def test_full_covariance_diagnostic_includes_signal_background_correlation(wls):
    n, r, start, dt = 384, 4, 32, .12
    time = (np.arange(n)-start)*dt
    source = 3.1 + 720.*np.exp(-time/1.8)+225.*np.exp(-time/8.4)
    cfg = fit.FitConfig(dt,start=start,stop=n,rebin=r,components=2,export_axis=True,
                        loss="measured_wls" if wls else "poisson",max_iter=180)
    point = fit.fit_trace(source,cfg)
    v = point.values
    assert v["valid"]
    # Independent native-domain Jacobian and covariance in raw, not log, units.
    t = time[start:]
    a = np.array([v["amp_1"],v["amp_2"]])
    taus = np.array([v["tau_1"],v["tau_2"]])
    j = np.exp(-t[:,None]/taus)
    jac = np.c_[j,j*t[:,None]*a/taus**2,np.ones(len(t))].reshape(-1,r,5).sum(1)
    w = np.maximum(point.observed,1.) if wls else point.fitted
    cov = np.linalg.inv(jac.T@(jac/w[:,None]))
    def value(z):
        amp, tt = z[:2], z[2:4]
        alpha = amp*np.exp(-time[:r,None]/tt).sum(0)
        return alpha@tt**2/(alpha@tt)*n/(n-r)
    p = np.r_[a,taus,v["background"]]
    e = np.eye(5)*1.e-5
    g = np.array([(value(p+d)-value(p-d))/2.e-5 for d in e])
    np.testing.assert_allclose(v["tau_export_se"],np.sqrt(g@cov@g),rtol=1e-6)
    assert v["tau_export_int"] != v["tau_int"]
    plain = fit.fit_trace(source, replace(cfg, export_axis=False))
    np.testing.assert_array_equal(plain.fitted,point.fitted)


@pytest.mark.parametrize("extra", [
    {"start":False}, {"start":8.}, {"n_bins":160.}, {"start":-4},
    {"rebin":True}, {"dt_ns":True}, {"dt_ns":0.}, {"label_axis":"true"},
    {"amplitude":[-1.,2.]}, {"tau":[0.,8.]}, {"tau":[np.nan,8.]},
    {"amplitude":[np.inf,10.]}, {"tau":[np.inf,10.]},
])
def test_project_does_not_silently_drop_invalid_components(extra):
    fields = dict(amplitude=[1.,2.],tau=[3.,6.],start=8,rebin=4,dt_ns=.1,n_bins=160)
    with pytest.raises(ValueError):
        projection.export_projection(**{**fields,**extra})
