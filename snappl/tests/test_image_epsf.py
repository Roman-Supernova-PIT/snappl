import types

import numpy as np
import pytest
from scipy.special import erf

from snappl.psf import PSF

SIGMA = 1.2


def integrated_gaussian( shape, x, y, flux, sigma=SIGMA ):
    """Pixel-integrated circular Gaussian with total flux, centred at (x, y)."""
    def edges( n, c ):
        e = ( np.arange( n + 1 ) - 0.5 - c ) / ( np.sqrt( 2. ) * sigma )
        return 0.5 * np.diff( erf( e ) )
    return flux * np.outer( edges( shape[0], y ), edges( shape[1], x ) )


@pytest.fixture( scope='module' )
def star_field():
    rng = np.random.default_rng( 42 )
    shape = ( 600, 600 )
    data = np.zeros( shape )
    for x, y, f in zip( rng.uniform( 20, 580, 250 ), rng.uniform( 20, 580, 250 ),
                        10 ** rng.uniform( 3.3, 4.7, 250 ) ):
        data += integrated_gaussian( shape, x, y, f )
    data += 10. + rng.normal( 0., 1., shape )
    data[ rng.integers( 0, 600, 500 ), rng.integers( 0, 600, 500 ) ] = np.nan
    flags = np.zeros( shape, dtype=np.uint32 )
    flags[ rng.integers( 0, 600, 500 ), rng.integers( 0, 600, 500 ) ] = 1
    return types.SimpleNamespace( data=data, flags=flags, band='F062' )


@pytest.fixture( scope='module' )
def epsf( star_field ):
    return PSF.get_psf_object( 'image_epsf', x=300., y=300., sca=1, image=star_field, encircled_energy=1. )


def test_image_epsf_stamp( epsf ):
    assert epsf.nstars >= 100
    assert epsf.stamp_size == 25
    stamp = epsf.get_stamp( 300., 300. )
    assert stamp.shape == ( 25, 25 )
    assert stamp.sum() == pytest.approx( 1., abs=0.01 )
    truth = integrated_gaussian( ( 25, 25 ), 12., 12., 1. )
    assert np.abs( stamp - truth ).max() < 0.02 * truth.max()


def test_image_epsf_flux_and_position( epsf ):
    x, y = 300.3, 299.6
    star = integrated_gaussian( ( 25, 25 ), x - 288., y - 288., 5000. )
    model = epsf.get_stamp( x, y, x0=300, y0=300 )
    assert ( star * model ).sum() / ( model * model ).sum() == pytest.approx( 5000., rel=0.01 )
    yy, xx = np.indices( model.shape )
    assert ( model * xx ).sum() / model.sum() == pytest.approx( x - 288., abs=0.03 )
    assert ( model * yy ).sum() / model.sum() == pytest.approx( y - 288., abs=0.03 )


def test_image_epsf_encircled_energy_scales_stamp( star_field ):
    psf = PSF.get_psf_object( 'image_epsf', x=300., y=300., sca=1, image=star_field, encircled_energy=0.9 )
    assert psf.get_stamp( 300., 300. ).sum() == pytest.approx( 0.9, abs=0.01 )


def test_image_epsf_stpsf_encircled_energy( star_field ):
    psf = PSF.get_psf_object( 'image_epsf', x=300., y=300., sca=1, image=star_field, norm_radius=5. )
    assert 0.85 < psf.encircled_energy < 1.
    assert psf.get_stamp( 300., 300. ).sum() == pytest.approx( psf.encircled_energy, abs=0.01 )


@pytest.mark.filterwarnings( "ignore:No sources were found" )
def test_image_epsf_needs_image_and_stars( star_field ):
    with pytest.raises( ValueError, match="needs the image" ):
        PSF.get_psf_object( 'image_epsf', x=300., y=300., sca=1, encircled_energy=1. )
    blank = types.SimpleNamespace( data=np.random.default_rng( 1 ).normal( 0., 1., ( 200, 200 ) ),
                                   flags=np.zeros( ( 200, 200 ), dtype=np.uint32 ), band='F062' )
    with pytest.raises( ValueError, match="usable stars" ):
        PSF.get_psf_object( 'image_epsf', x=100., y=100., sca=1, image=blank, encircled_energy=1. )
