"""Synthetic low-intercept tests, with oracle checks in count (not log) units."""
from dataclasses import replace
from unittest.mock import patch

import numpy as np
import pytest

from pl1 import fit


def decay():
    j = np.arange(280)*.2
    return np.array([400.,200.,35.]) @ np.exp(-j[None,:]/np.array([2.7,10.,32.])[:,None])


def cfg(loss, **changes):
    return replace(fit.FitConfig(.2, rebin=4, components=3, loss=loss, max_iter=24), **changes)


@pytest.mark.parametrize("loss,seeds", [
    ("measured_wls", [31, 35, 41, 47, 53]), ("poisson",[2, 4, 8, 11, 16])])
def test_noisy_restarts_preserve_every_converged_row_and_the_objective(loss,seeds):
    y=np.array([np.random.default_rng(i).poisson(decay()) for i in seeds+[17,18,19,20,21]])
    c=cfg(loss)
    original=fit._solve_batch
    def without_restart(*args, **kw):
        z=original(*args, **kw)
        if kw.get('zero_face') or loss=='poisson' and kw.get('polish'):
            z[:,8]=0
        return z
    with patch.object(fit,'_solve_batch',side_effect=without_restart):
        before=fit.fit_map(y,c).maps
    m=fit.fit_map(y,c).maps
    assert before["valid"].all() and m["valid"].all()
    fixed=np.flatnonzero((~before["converged"]) & m["converged"])
    assert len(fixed)>=1
    for key in m:
        np.testing.assert_array_equal(before[key][before["converged"]],m[key][before["converged"]])
    for i in fixed:
        q=fit.fit_trace(y[i],c)
        assert q.values["valid"]
        b=m["background"][i]
        obs=y[i].reshape(-1,4).sum(1)
        t=.2*np.arange(len(y[i]))
        mu=(b+sum(m[f'amp_{k}'][i]*np.exp(-t/m[f'tau_{k}'][i]) for k in (1,2,3))).reshape(-1,4).sum(1)
        np.testing.assert_allclose(q.observed,obs,rtol=0,atol=0)
        np.testing.assert_allclose(q.fitted,mu,rtol=2e-7)
        keep=obs>0
        d=2*((mu-obs).sum()+(obs[keep]*np.log(obs[keep]/mu[keep])).sum())
        np.testing.assert_allclose(m["quality"][i],d/(len(obs)-7),rtol=1e-9)
        if loss=="measured_wls":
            assert b==0
            var=np.maximum(obs,1.)
            assert np.sum(4*(obs-mu)/var) <= 1e-9
            obj=((obs-mu)**2/var).sum()
            np.testing.assert_allclose(m["wls_reduced"][i],obj/(len(obs)-7),rtol=1e-11)
        else:
            score=np.sum(4*(obs-mu)/mu)
            assert score<=1e-7 if b==0 else abs(score)<1e-5


@pytest.mark.parametrize("b", [-.03, .01, .2, 4.])
def test_wls_zero_face_enforces_the_one_sided_intercept_score(b):
    c=cfg("measured_wls",max_iter=200)
    grid=fit._grid(c,280)
    y=(decay()+b).reshape(1,-1,4).sum(2)
    assert y.min()>0
    seed=np.log([[400.,200.,35.,2.7,10.,32.,.001]])
    limited=fit._solve_batch(np,y,seed,grid,c,None,polish=True,zero_face=True)
    # In this example a small positive offset must remain positive.
    if b>0:
        assert not bool(limited[0,8])
        solved=fit.fit_trace(decay()+b,c)
        assert solved.values["valid"]
        estimate=solved.values["background"]
        assert estimate>0
        # One microcount absolute tolerance; test the exact conditional score separately.
        np.testing.assert_allclose(estimate,b,rtol=1e-5,atol=1e-6)
        score=np.sum(4*(solved.observed-solved.fitted)/np.maximum(solved.observed,1.))
        assert abs(score)<1.e-10
    else:
        assert bool(limited[0,8])
        # Even on the active face uncertainty still includes the free B column.
        assert np.all(limited[0,9:9+49].reshape(7,7)[-1]>0)
        p=np.exp(limited[0,:6])
        model=(p[:3] @ np.exp(-.2*np.arange(280)/p[3:,None])).reshape(-1,4).sum(1)
        assert np.sum((y-model)*4/np.maximum(y,1.)) < 0


@pytest.mark.parametrize("changes", [
    {"loss":"poisson"}, {"background":0.},
    {"background_start":0,"background_stop":12,"start":16}])
def test_disallowed_face_trials(changes):
    c=replace(cfg("measured_wls"),**changes)
    g=fit._grid(c,280)
    with pytest.raises(ValueError,match="zero-face"):
        fit._solve_batch(np,np.ones((1,len(g.widths))),np.zeros((1,g.p)),
                         g,c,None,polish=True,zero_face=True)


@pytest.mark.parametrize("loss",["poisson","measured_wls"])
def test_reference_zero_and_small_positive_have_independent_count_scores(loss):
    n=280
    src=np.r_[np.zeros(20),decay()]
    for b in (0.,.002,.1):
        c=cfg(loss,max_iter=220,start=20,stop=n+20,background_start=0,background_stop=20)
        q=fit.fit_trace(src+b,c)
        assert q.values["valid"]
        np.testing.assert_allclose(q.values["background"],b,atol=1.e-6)
        np.testing.assert_allclose(q.fitted,q.observed,rtol=1e-6,atol=2e-7)
