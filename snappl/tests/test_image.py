import pytest
import pathlib
import numbers

import numpy as np
import astropy
import astropy.io.fits
import fitsio.header

import snappl.db.db
from snappl.image import Image, FITSImage, FITSImageStdHeaders, RomanDatamodelImage
from snappl.wcs import AstropyWCS
from snappl_ou2024.wcs import GalsimWCS
from snappl.provenance import Provenance
from snappl.config import Config

# TODO : refactor tests and fixtures not to need snappl_ou2024
# (cf: conftest.py)


# ======================================================================
# Image tests

def test_position_angle( ou2024image_module ):
    # Really, this is testing that the position_angle code gives
    # the same answer as the formula Russel harvested from some
    # IDL code.
    hdr = ou2024image_module.get_fits_header()
    det = hdr['CD1_1'] * hdr['CD2_2'] - hdr['CD1_2'] * hdr['CD2_1']
    sgn = -1 if det < 0 else 1
    ang1 = np.arctan2( sgn * hdr['CD1_2'], sgn * hdr['CD1_1'] ) * 180. / np.pi
    ang2 = np.arctan2( -hdr['CD2_1'], hdr['CD2_2'] ) * 180. / np.pi
    assert ang1 == pytest.approx( ang2, abs=0.75 )
    compang = ( ang1 + ang2 ) / 2.
    assert ou2024image_module.position_angle == pytest.approx( compang, abs=0.01 )


def test_get_and_find_image( loaded_ou2024_test_l2images, dbclient ):
    prov = Provenance.get_provs_for_tag( 'dbou2024_test', process='import_ou2024_l2images' )
    with snappl.db.db.DBCon( dictcursor=True ) as dbcon:
        images = dbcon.execute( "SELECT * FROM l2image WHERE provenance_id=%(provid)s", {'provid': prov.id} )

    def check_image( image, imagedict ):
        # Make sure the properties got loaded from the database
        # (This is why we are checking the underscore properties,
        # so the lazy-loading won't get hit.)
        # (sky_level and zeropoint aren't in the database, so don't check those.)
        assert image.id == imagedict['id']
        assert image.full_filepath == ( pathlib.Path( Config.get().value( 'system.ou24.images' ) )
                                        / imagedict['filepath'] )
        for prop in ( 'width', 'height', 'observation_id', 'sca', 'ra', 'dec',
                      'ra_corner_00', 'ra_corner_01', 'ra_corner_10', 'ra_corner_11',
                      'dec_corner_00', 'dec_corner_01', 'dec_corner_10', 'dec_corner_11',
                      'band', 'mjd', 'position_angle', 'exptime' ):
            if isinstance( imagedict[prop], numbers.Real ) and not isinstance( imagedict[prop], numbers.Integral ):
                assert getattr( image, f'_{prop}' ) == pytest.approx( imagedict[prop], rel=1e-7 )
                assert getattr( image, prop ) == pytest.approx( imagedict[prop], rel=1e-7 )
            else:
                assert getattr( image, f'_{prop}' ) == imagedict[prop]
                assert getattr( image, prop ) == imagedict[prop]

    im = Image.get_image( images[0]['id'] )
    check_image( im, images[0] )

    # Try a bunch of find images combinations

    for provargs in [ { 'provenance': images[0]['provenance_id'] },
                      { 'provenance_tag': 'dbou2024_test', 'process': 'import_ou2024_l2images' } ]:
        ims = Image.find_images( observation_id='38645', sca=15, **provargs )
        assert len(ims) == 1
        ims = Image.find_images( observation_id='38645', sca=15, band='Y106', **provargs )
        assert len(ims) == 1
        ims = Image.find_images( observation_id='38645', sca=15, band='R062', **provargs )
        assert len(ims) == 0
        ims = Image.find_images( band='Y106', **provargs )
        assert len(ims) == 8

        ims = Image.find_images( ra=7.5, dec=-44.92, **provargs )
        assert len(ims) == 1
        assert ims[0].observation_id == '13205'
        assert ims[0].sca == 1
        ims = Image.find_images( ra=7.50, dec=-44.75, **provargs )
        assert len(ims) == 4
        ims = Image.find_images( ra=7.55, dec=-44.81, **provargs )
        assert len(ims) == 8

        ims = Image.find_images( ra_min=7.52, **provargs )
        assert len(ims) == 5
        assert all( i.ra >= 7.52 for i in ims )
        ims = Image.find_images( ra_min=7.52, ra_max=7.54, **provargs )
        assert len(ims) == 3
        assert all( i.ra >= 7.52 for i in ims )
        assert all( i.ra <= 7.54 for i in ims )
        ims = Image.find_images( ra_min=7.52, ra_max=7.54, dec_min=-44.85, dec_max=-44.8, **provargs )
        assert len(ims) == 1
        assert ims[0].observation_id == '19009'

        ims = Image.find_images( mjd_min=62450., mjd_max=62470., **provargs )
        assert len(ims) == 2
        assert all( i.mjd >= 62450. and i.mjd <= 62470. for i in ims )

        ims = Image.find_images( position_angle_min=20., position_angle_max=120., **provargs )
        assert len(ims) == 3
        assert all( i.position_angle >= 20. and i.position_angle <= 120. for i in ims )

        # Look at order_by, limit, and offset
        ims = Image.find_images( order_by='mjd', **provargs )
        assert len(ims) == 8
        mjds = [ i.mjd for i in ims ]
        mjds.sort()
        assert mjds == [ i.mjd for i in ims ]
        pas = [ i.position_angle for i in ims ]
        pas.sort()
        assert pas != [ i.position_angle for i in ims ]
        ims = Image.find_images( order_by='position_angle', **provargs )
        assert len(ims) == 8
        pas = [ i.position_angle for i in ims ]
        pas.sort()
        assert pas == [ i.position_angle for i in ims ]
        ims = Image.find_images( order_by='position_angle', limit=2, **provargs )
        assert len(ims) == 2
        assert pas[0:2] == [ i.position_angle for i in ims ]
        ims = Image.find_images( order_by='position_angle', limit=2, offset=2, **provargs )
        assert len(ims) == 2
        assert pas[2:4] == [ i.position_angle for i in ims ]

    with pytest.raises( ValueError, match=( r'Must specify either provenance, or both of provenance_tag and process; '
                                            r'cannot specify both provenance and provenance_tag' ) ):
        Image.find_images( provenance=images[0]['provenance_id'],
                           provenance_tag='dbou2024_test', process='import_ou2024_l2images' )


# ======================================================================
# FITSImage tests
# Note that some of these tests use the ou2024image fixtures.
#   The reason is that the functions we're testing requires some
#   stuff that isn't defined in FITSImage.  However, all the
#   tests in this section tests the functions which themselves
#   are defined in FITSImage.

def test_fits_fitsio_header_to_astropy_header():
    hdr = fitsio.header.FITSHDR()
    hdr.add_record( fitsio.header.FITSRecord( { 'name': 'TEST1', 'value': 1, 'comment': 'testing 1' } ) )
    hdr.add_record( "TEST2   =                 42.0 / testing 2" )
    hdr.add_record( fitsio.header.FITSRecord( { 'name': 'TEST3', 'value': 'kittens', 'comment': 'testing 3' } ) )
    # hdr.add_record( fitsio.header.FITSRecord( { 'name': 'COMMENT', 'value': 'this is the first comment' } ) )
    # hdr.add_record( fitsio.header.FITSRecord( { 'name': 'COMMENT', 'value': 'this is the second comment' } ) )
    hdr.add_record( 'COMMENT this is the first comment' )
    hdr.add_record( 'COMMENT this is the second comment' )

    ahdr = FITSImage._fitsio_header_to_astropy_header( hdr )

    for i, (kw, val, com, rec) in enumerate( zip( [ 'TEST1', 'TEST2', 'TEST3', 'COMMENT', 'COMMENT' ],
                                                  [ 1, 42.0, 'kittens',
                                                    'this is the first comment', 'this is the second comment'],
                                                  [ 'testing 1', 'testing 2', 'testing 3', '', '' ],
                                                  ahdr ) ):
        assert ahdr[i] == val
        assert ahdr.comments[i] == com
        if kw != 'COMMENT':
            assert ahdr[rec] == val
            assert ahdr.comments[rec] == com


def test_fits_astropy_header_to_fitsio_header():
    ahdr = astropy.io.fits.header.Header()
    ahdr.append( ('TEST1', 1, 'testing 1') )
    ahdr.append( ('TEST2', 42.0, 'testing 2') )
    ahdr.append( ('TEST3', 'kittens', 'testing 3') )
    ahdr.append( ('COMMENT', 'this is the first comment') )
    ahdr.append( ('COMMENT', 'this is the second comment') )

    hdr = FITSImage._astropy_header_to_fitsio_header( ahdr )

    for i, (kw, val, com, rec) in enumerate( zip( [ 'TEST1', 'TEST2', 'TEST3', 'COMMENT', 'COMMENT' ],
                                                  [ 1, 42.0, 'kittens',
                                                    'this is the first comment', 'this is the second comment'],
                                                  [ 'testing 1', 'testing 2', 'testing 3', '', '' ],
                                                  ahdr ) ):
        assert hdr.records()[i]['name'] == kw
        assert hdr.records()[i]['value'] == val
        if 'comment' in hdr.records()[i]:
            assert hdr.records()[i]['comment'] == com
        if kw != 'COMMENT':
            assert hdr[kw] == val


def test_fits_get_wcs( ou2024image, fitsimage_module, check_wcs ):
    assert isinstance( fitsimage_module._wcs, AstropyWCS )
    assert fitsimage_module.get_wcs() is fitsimage_module._wcs
    assert ou2024image._wcs is None
    wcs = ou2024image.get_wcs()
    assert isinstance( wcs, AstropyWCS )
    assert wcs is ou2024image._wcs
    check_wcs( wcs )

    apwcs = ou2024image.get_wcs( wcsclass="AstropyWCS" )
    assert apwcs is wcs
    assert apwcs is ou2024image._wcs

    gswcs = ou2024image.get_wcs( wcsclass="GalsimWCS" )
    assert isinstance( gswcs, GalsimWCS )
    assert gswcs is ou2024image._wcs
    check_wcs( gswcs )

    # Make sure it's not recreated if we get the same class again
    newgswcs = ou2024image.get_wcs( wcsclass="GalsimWCS" )
    assert newgswcs is gswcs
    assert newgswcs is ou2024image._wcs


def test_fits_get_cutout( ou2024image_module ):
    image = ou2024image_module
    assert image.image_shape == ( 4088, 4088 )
    cutout = image.get_cutout( 200, 400, 11 )
    assert isinstance( cutout, FITSImage )
    assert isinstance( cutout._data, np.ndarray )
    assert cutout.image_shape == ( 11, 11 )
    # Remember numpy arrays are indexed y, x
    assert np.all( cutout._data == image._data[ 395:406, 195:206  ] )
    assert np.all( cutout._noise == image._noise[ 395:406, 195:206 ] )
    assert np.all( cutout._flags == image._flags[ 395:406 , 195:206 ] )

    with pytest.raises( astropy.nddata.utils.PartialOverlapError ):
        _ = image.get_cutout( 5, 2048, 21 )

    with pytest.raises( astropy.nddata.utils.PartialOverlapError ):
        _ = image.get_cutout( 2048, 4085, 21 )

    with pytest.raises( astropy.nddata.utils.NoOverlapError ):
        _ = image.get_cutout( 2048, 4200, 21 )

    # Repeat the above but now with mode='partial'
    cutout = image.get_cutout( 5, 2048, 21, mode='partial', fill_value=np.nan )
    np.testing.assert_equal( cutout._data[:, 0:5], np.nan )


    cutout2 = image.get_cutout( 2048, 4085, 21, mode='partial', fill_value=np.nan)
    np.testing.assert_equal( cutout2._data[-8:, :], np.nan )
    with pytest.raises( astropy.nddata.utils.NoOverlapError ):
        _ = image.get_cutout( 2048, 4200, 21, mode='partial', fill_value=np.nan)


def test_fits_get_ra_dec_cutout( ou2024image_module ):
    image = ou2024image_module
    # Choose the ra, dec around the SN in the test images
    ra, dec = 7.551093401915147, -44.80718106491529

    wcs = image.get_wcs()
    x, y = wcs.world_to_pixel( ra, dec )
    x = int( np.floor( x + 0.5 ) )
    y = int( np.floor( y + 0.5 ) )

    cutout = image.get_ra_dec_cutout(ra, dec, 5)
    # assert isinstance( cutout, FITSImage )    # Won't work because we didn't pass a FITSImage...
    assert cutout.image_shape == ( 5, 5 )

    assert np.all( cutout.data == image.data[ y-2:y+3, x-2:x+3 ] )

    # Now we intentionally try to get a no overlap error.
    with pytest.raises(astropy.nddata.utils.NoOverlapError):
        ra, dec = 7.7, -45.0
        cutout = image.get_ra_dec_cutout(ra, dec, 5)

    # Now we intentionally try to get a partial overlap error.
    with pytest.raises(astropy.nddata.utils.PartialOverlapError):
        ra, dec = 7.6186202,-44.8483766
        cutout = image.get_ra_dec_cutout(ra, dec, 55)

    # Now try with mode='partial'
    cutout = image.get_ra_dec_cutout(ra, dec, 55, mode='partial', fill_value=np.nan)
    np.testing.assert_equal(np.sum(np.isnan(cutout.data)), 1485)


# Also incidentally tests Numpy2dImage.free
# TODO : test that loading data loads header
def test_fits_get_data( unloaded_fitsimage ):
    im = unloaded_fitsimage

    assert im._data is None
    assert im._noise is None
    assert im._flags is None

    # Accessing one of data, noise, or flags should only load that one
    assert im.data.shape == ( 1024, 1024 )
    assert im._data.shape == ( 1024, 1024 )
    assert im._noise is None
    assert im._flags is None
    im.free()
    assert im.noise.shape == ( 1024, 1024 )
    assert im._noise.shape == ( 1024, 1024 )
    assert im._data is None
    assert im._flags is None
    im.free()
    assert im.flags.shape == ( 1024, 1024 )
    assert im._flags.shape == ( 1024, 1024 )
    assert im._data is None
    assert im._noise is None

    # Clear
    im.free()
    assert im._data is None
    assert im._noise is None
    assert im._flags is None

    # Try loading without caching
    data, noise, flags = im.get_data()
    assert data.shape == ( 1024, 1024 )
    assert noise.shape == ( 1024, 1024 )
    assert flags.shape == ( 1024, 1024 )
    assert im._data is None
    assert im._noise is None
    assert im._flags is None

    # Try loading with caching
    data, noise, flags = im.get_data( cache=True )
    assert data.shape == ( 1024, 1024 )
    assert noise.shape == ( 1024, 1024 )
    assert flags.shape == ( 1024, 1024 )
    assert im._data is data
    assert im._noise is noise
    assert im._flags is flags

    # Try loading the cached data
    data, = im.get_data( which='data' )
    assert data is im._data
    noise, = im.get_data( which='noise' )
    assert noise is im._noise
    flags, = im.get_data( which='flags' )
    assert flags is im._flags
    data, noise, flags = im.get_data()
    assert im._data is data
    assert im._noise is noise
    assert im._flags is flags

    # Try always reloading
    data, = im.get_data( which='data', always_reload=True )
    assert data is not im._data
    noise, = im.get_data( which='noise', always_reload=True )
    assert noise is not im._noise
    flags, = im.get_data( which='flags', always_reload=True )
    assert flags is not im._flags
    data, noise, flags = im.get_data( always_reload=True )
    assert im._data is not data
    assert im._noise is not noise
    assert im._flags is not flags

    # Always reloading with cache
    origdata = im._data
    orignoise = im._noise
    origflags = im._flags
    data, noise, flags = im.get_data( always_reload=True, cache=True )
    assert data is im._data
    assert data is not origdata
    assert noise is im._noise
    assert noise is not orignoise
    assert flags is im._flags
    assert flags is not origflags


def test_fits_set_data( unloaded_fitsimage ):
    image = unloaded_fitsimage

    origim = image.data
    orignoi = image.noise
    origfl = image.flags
    try:
        image.data = origim + 1
        assert np.all( origim + 1 == image.data )
        image.noise = orignoi + 1
        assert np.all( orignoi + 1 == image.noise )
        image.flags = origfl + 1
        assert np.all( origfl + 1 == image.flags )

        with pytest.raises( TypeError, match="Data must be a 2d numpy array of floats." ):
            image.data = 'cheese'
        with pytest.raises( TypeError, match="Data must be a 2d numpy array of floats." ):
            image.data = origfl
        with pytest.raises( TypeError, match="Data must be a 2d numpy array of floats." ):
            image.data = np.array( [1., 2., 3.] )
        with pytest.raises( TypeError, match="Flags must be a 2d numpy array of integers." ):
            image.flags = origim
        with pytest.raises( TypeError, match="Flags must be a 2d numpy array of integers." ):
            image.flags = np.array( [1, 2, 3] )

    finally:
        # Gotta restore the module-scope fixture's data!
        image._data = origim
        image._noise = orignoi
        image._flags = origfl


def test_fits_std_imagenames( unloaded_fitsimage_basepath ):
    base = unloaded_fitsimage_basepath
    im = FITSImage( base, std_imagenames=True )
    assert isinstance( im.get_fits_header(), astropy.io.fits.header.Header )
    assert im.path == pathlib.Path( f'{base}_image.fits' )
    assert im.noisepath == pathlib.Path( f'{base}_noise.fits' )
    assert im.flagspath == pathlib.Path( f'{base}_flags.fits' )

    assert im.data.shape == (1024, 1024)
    assert im.noise.shape == (1024, 1024)
    assert im.flags.shape == (1024, 1024)

    bpath = 'test_fits_std_imagenames'
    ipath = pathlib.Path( f"{bpath}_image.fits" )
    npath = pathlib.Path( f"{bpath}_noise.fits" )
    fpath = pathlib.Path( f"{bpath}_flags.fits" )
    try:
        assert not ipath.exists()
        assert not npath.exists()
        assert not fpath.exists()

        rng = np.random.default_rng()
        data = np.float32( rng.uniform( size=(256, 256) ) )
        noise = np.float32( rng.uniform( size=(256, 256) ) )
        flags = np.int16( rng.integers( 2, size=(256, 256) ) )
        newim = FITSImage( path='test_fits_std_imagenames', std_imagenames=True,
                           data=data, noise=noise, flags=flags, header=im.get_fits_header() )
        assert newim._data is data
        assert newim._noise is noise
        assert newim._flags is flags

        newim.save()
        assert ipath.is_file()
        assert npath.is_file()
        assert fpath.is_file()

        testim = FITSImage( path=bpath, std_imagenames=True )
        assert np.all( testim.data == data )
        assert np.all( testim.noise == noise )
        assert np.all( testim.flags == flags )

        # Make sure we can't overwrite
        with pytest.raises( RuntimeError, match=( r"FITSImage.save: overwrite is False, but "
                                                  r"image file\(s\) already exist" ) ):
            newim.save()

        # Make sure we can overwrite
        newim._data = data + 1.
        newim._noise = noise + 1.
        newim._flags = flags + 1
        newim.save( overwrite=True )
        testim = FITSImage( path=bpath, std_imagenames=True )
        assert np.allclose( testim.data, data + 1., atol=1e-6 )
        assert np.allclose( testim.noise, noise + 1., atol=1e-6 )
        assert np.all( testim.flags == flags + 1 )

    finally:
        ipath.unlink( missing_ok=True )
        npath.unlink( missing_ok=True )
        fpath.unlink( missing_ok=True )

# TODO : test saving with WCS


# ======================================================================
# ManualFITSImage tests


def test_manual_fits_image( manual_fits_image ):
    assert isinstance( manual_fits_image._data, np.ndarray )
    assert manual_fits_image._data.shape == ( 25, 25 )
    assert manual_fits_image._data.dtype == np.float32
    assert np.all( manual_fits_image._data == 1.0 )
    assert isinstance( manual_fits_image._noise, np.ndarray )
    assert manual_fits_image._noise.shape == ( 25, 25 )
    assert manual_fits_image._noise.dtype == np.float32
    assert np.all( manual_fits_image._noise == 0.0 )
    assert isinstance( manual_fits_image._flags, np.ndarray )
    assert manual_fits_image._flags.shape == ( 25, 25 )
    assert manual_fits_image._flags.dtype == np.uint32
    assert np.all( manual_fits_image._flags == 0 )


    # Test the data setter
    manual_fits_image._data = np.ones((25, 25), dtype=np.float32) * 2.0
    assert np.all( manual_fits_image._data == 2.0 )

    # Test the noise setter
    manual_fits_image._noise = np.ones((25, 25), dtype=np.float32) * 3.0
    assert np.all( manual_fits_image._noise == 3.0 )

    # Test the flags setter
    manual_fits_image._flags = np.zeros((25, 25), dtype=np.uint32) + 1
    assert np.all( manual_fits_image._flags == 1 )

    # Test the header
    hdr = manual_fits_image.get_fits_header()
    assert isinstance(hdr, astropy.io.fits.header.Header)
    assert hdr is manual_fits_image._header


# ======================================================================
# FITSImageOnDisk tests
#
# TODO

# ======================================================================
# FITSImageStdHeaders tests
#
# TODO MORE

@pytest.fixture( scope='module' )
def kws_for_fitsimagestdhdrs():
    props = { 'observation_id': 'foo',
              'sca': 0,
              'ra': 42.,
              'dec': -13.,
              'band': 'R',
              'mjd': 64738.,
              'position_angle': 32.,
              'exptime': 10.,
              'sky_level': 12,
              'zeropoint': 25. }
    # These are the keywords defined in as the default for the constructor header_kws property
    std_kws = { 'observation_id': "POINTING",
                'sca': "SCA",
                'ra': "RA",
                'dec': "DEC",
                'band': "BAND",
                'mjd': "MJD",
                'position_angle': "POSANG",
                'exptime': "EXPTIME",
                'sky_level': "SKYLEVEL",
                'zeropoint': "ZPT" }
    kws = { 'observation_id': 'A', 'sca': 'B', 'ra': 'C', 'dec': 'D', 'band': 'E', 'mjd': 'F',
            'position_angle': 'G', 'exptime': 'H', 'sky_level': 'I', 'zeropoint': 'J' }

    return props, std_kws, kws


def test_create_fitsimagestdheaders( kws_for_fitsimagestdhdrs ):
    props, std_kws, kws = kws_for_fitsimagestdhdrs
    data = np.ones( (256, 128) )
    noise = np.zeros( (256, 128) )

    # Make sure default keywords work
    im = FITSImageStdHeaders( full_filepath="/tmp/foo.fits", data=data, noise=noise, **props )
    hdr = im.get_fits_header()
    assert all( hdr[kw] == props[prop] for prop, kw in std_kws.items() )
    assert np.all( im.data == 1.0 )
    assert np.all( im.noise == 0.0 )

    # Make keywords other than the defaults work
    im = FITSImageStdHeaders( full_filepath="/tmp/foo.fits", data=data, noise=noise, header_kws=kws, **props )
    hdr = im.get_fits_header()
    assert all( hdr[kw] == props[prop] for prop, kw in kws.items() )


def test_set_prop_fitsimagestdheaders( kws_for_fitsimagestdhdrs ):
    props, std_kws, kws = kws_for_fitsimagestdhdrs
    data = np.ones( (256, 128) )
    noise = np.zeros( (256, 128) )

    im = FITSImageStdHeaders( full_filepath="/tmp/foo.fits", data=data, noise=noise )
    hdr = im.get_fits_header()
    # We didn't intitialize any of the values, so none of them should bein the header yet
    assert all( kw not in hdr for kw in std_kws.values() )
    for prop, val in props.items():
        if prop != 'zeropoint':
            # Can't set a zeropoint, those can only be set at construction
            setattr( im, prop, val )
    hdr = im.get_fits_header()
    assert all( hdr[ std_kws[prop] ] == val for prop, val in props.items() if prop != 'zeropoint' )


# ======================================================================
# RomanDatamodelImage tests

def test_romandatamodel_image( romandatamodel_image ):
    im = romandatamodel_image

    assert im.observation_id == '?'
    assert im.sca == 1
    assert im.band == 'F106'
    assert im.mjd == pytest.approx( 60627.50030, abs=1e-5 )
    assert im.exptime == pytest.approx( 51.68, abs=0.01 )
    # Sky level is not in the test image, so im.sky_level will fail.  Later (ricksim) images seem to have it.

    # Data is now np.ndarray, even though that's not what you get from
    # roman_datamodel.  We do conversions when we read them, applying
    # the pixel area map, and we also cache the data without holding the
    # RDM image open.
    assert isinstance( im.data, np.ndarray )
    assert isinstance( im.noise, np.ndarray )
    assert isinstance( im.flags, np.ndarray )

    assert im.data.shape == ( 4088, 4088 )
    # Looks like they're coming in little-endian.  (Really maybe native
    # type?  If tests are failing for you on a big-endian machine, then
    # probably replace all the < below with =.)
    assert im.data.dtype == "<f4"

    assert im.noise.shape == im.data.shape
    assert im.noise.dtype == "<f4"

    assert im.flags.shape == im.data.shape
    assert im.flags.dtype == "<u4"

    assert im.data[1896:1932, 3800:3835].sum() == pytest.approx( 1050.724, rel=1e-5 )
    assert im.noise[1896:1932, 3800:3835].sum() == pytest.approx( 210.32771, rel=1e-5 )
    assert im.sb_data[1896:1932, 3800:3835].sum() == pytest.approx( 1053.467, rel=1e-5 )
    assert im.sb_noise[1896:1932, 3800:3835].sum() == pytest.approx( 210.87682, rel=1e-5 )
    assert np.nanmedian( np.fabs( im.data - im.sb_data ) / np.fabs( im.data ) ) == pytest.approx( 0.0052, abs=0.0001 )

    data, noise, flags = im.get_data()
    assert data is im.data
    assert noise is im.noise
    assert flags is im.flags

    im._data = None
    im._noise = None
    im._flags = None
    data, noise, flags = im.get_data()
    assert all( i is not None for i in [ data, noise, flags ] )
    assert all( i is None for i in [ im._data, im._noise, im._flags ] )

    data, noise, flags = im.get_data( cache=True )
    assert data is im.data
    assert noise is im.noise
    assert flags is im.flags

    data, noise, flags = im.get_data( always_reload=True )
    assert data is not im.data
    assert noise is not im.noise
    assert flags is not im.flags
    assert isinstance( data, np.ndarray )
    np.testing.assert_allclose( data, im.data, rtol=1e-5 )
    np.testing.assert_allclose( noise, im.noise, rtol=1e-5 )
    assert np.all( flags == im.flags )

    olddata, oldnoise, oldflags = data, noise, flags
    data, noise, flags = im.get_data( always_reload=True, cache=True )
    assert data is not olddata
    assert noise is not oldnoise
    assert flags is not oldflags
    assert data is im.data
    assert noise is im.noise
    assert flags is im.flags
    np.testing.assert_allclose( data, olddata, rtol=1e-5 )
    np.testing.assert_allclose( noise, oldnoise, rtol=1e-5 )
    assert np.all( flags == oldflags )

    props = [ 'data', 'noise', 'flags' ]
    for prop in props:
        res = im.get_data( prop, always_reload=True )[0]
        assert res is not getattr( im, prop )
        assert isinstance( res, np.ndarray )
        if prop == 'flags':
            assert np.all( res == im.flags )
        else:
            np.testing.assert_allclose( res, getattr(im, prop), rtol=1e-5 )


# These are just copied wholesale from the FITSImage tests -Cole
def test_romandatamodel_flags_first( romandatamodel_image_path ):
    # flags read before data or noise loads and caches all three.
    im = RomanDatamodelImage( romandatamodel_image_path )
    flags = im.flags
    assert isinstance( flags, np.ndarray )
    assert flags.shape == ( 4088, 4088 )
    assert im.flags is flags
    assert isinstance( im._data, np.ndarray )
    assert isinstance( im._noise, np.ndarray )


def test_romandatamodel_get_cutout(romandatamodel_image):
    image = romandatamodel_image
    assert image.image_shape == (4088, 4088)
    cutout = image.get_cutout(200, 400, 11)
    print(type(cutout))
    assert isinstance(cutout, RomanDatamodelImage)
    assert isinstance(cutout.data, np.ndarray)
    assert cutout.image_shape == (11, 11)
    # Remember numpy arrays are indexed y, x
    assert np.all(cutout.data == image.data[395:406, 195:206])
    assert np.all(cutout.noise == image.noise[395:406, 195:206])
    assert np.all(cutout.flags == image.flags[395:406, 195:206])

    with pytest.raises(astropy.nddata.utils.PartialOverlapError):
        _ = image.get_cutout(5, 2048, 21)

    with pytest.raises(astropy.nddata.utils.PartialOverlapError):
        _ = image.get_cutout(2048, 4085, 21)

    with pytest.raises(astropy.nddata.utils.NoOverlapError):
        _ = image.get_cutout(2048, 4200, 21)

    # Repeat the above but now with mode='partial'
    cutout = image.get_cutout(5, 2048, 21, mode="partial", fill_value=np.nan)
    np.testing.assert_equal(cutout.data[:, 0:5], np.nan)

    cutout2 = image.get_cutout(2048, 4085, 21, mode="partial", fill_value=np.nan)
    np.testing.assert_equal(cutout2.data[-8:, :], np.nan)
    with pytest.raises(astropy.nddata.utils.NoOverlapError):
        _ = image.get_cutout(2048, 4200, 21, mode="partial", fill_value=np.nan)


# These are just copied wholesale from the FITSImage tests -Cole
def test_romandatamodel_get_cutout_return_fits(romandatamodel_image):
    image = romandatamodel_image
    assert image.image_shape == (4088, 4088)
    cutout = image.get_cutout(200, 400, 11, return_FITS=True)
    print(type(cutout))
    assert isinstance(cutout, FITSImage)
    assert isinstance(cutout.data, np.ndarray)
    assert cutout.image_shape == (11, 11)
    # Remember numpy arrays are indexed y, x
    assert np.all(cutout.data == image.data[395:406, 195:206])
    assert np.all(cutout.noise == image.noise[395:406, 195:206])
    assert np.all(cutout.flags == image.flags[395:406, 195:206])

    with pytest.raises(astropy.nddata.utils.PartialOverlapError):
        _ = image.get_cutout(5, 2048, 21)

    with pytest.raises(astropy.nddata.utils.PartialOverlapError):
        _ = image.get_cutout(2048, 4085, 21)

    with pytest.raises(astropy.nddata.utils.NoOverlapError):
        _ = image.get_cutout(2048, 4200, 21)

    # Repeat the above but now with mode='partial'
    cutout = image.get_cutout(5, 2048, 21, mode="partial", fill_value=np.nan)
    np.testing.assert_equal(cutout.data[:, 0:5], np.nan)

    cutout2 = image.get_cutout(2048, 4085, 21, mode="partial", fill_value=np.nan)
    np.testing.assert_equal(cutout2.data[-8:, :], np.nan)
    with pytest.raises(astropy.nddata.utils.NoOverlapError):
        _ = image.get_cutout(2048, 4200, 21, mode="partial", fill_value=np.nan)


def test_romandatamodel_get_ra_dec_cutout(romandatamodel_image):
    image = romandatamodel_image
    # Choose the ra, dec around the SN in the test images
    ra, dec = 79.92297134351307, 30.034265895651394

    wcs = image.get_wcs()

    x, y = wcs.world_to_pixel(ra, dec)
    x = int(np.floor(x + 0.5))
    y = int(np.floor(y + 0.5))

    cutout = image.get_ra_dec_cutout(ra, dec, 5)
    assert cutout.image_shape == (5, 5)

    assert np.all(cutout.data == image.data[y - 2 : y + 3, x - 2 : x + 3])

    # Now we intentionally try to get a no overlap error.
    with pytest.raises(astropy.nddata.utils.NoOverlapError):
        ra, dec = 7.7, -45.0
        cutout = image.get_ra_dec_cutout(ra, dec, 5)

    # Now we intentionally try to get a partial overlap error.
    with pytest.raises(astropy.nddata.utils.PartialOverlapError):
        ra,dec = 79.99455224685666, 29.974877149354448
        cutout = image.get_ra_dec_cutout(ra, dec, 55)

    # Now try with mode='partial'
    cutout = image.get_ra_dec_cutout(ra, dec, 55, mode="partial", fill_value=np.nan)
    np.testing.assert_equal(int(np.sum(np.isnan(cutout.data))), 2641)


def test_romandatamodel_set_data( romandatamodel_image ):
    image = romandatamodel_image

    origim = image.data
    orignoi = image.noise
    origfl = image.flags

    image.data = origim + 1
    np.testing.assert_allclose( origim + 1, image.data, rtol=1e-5 )
    image.noise = orignoi + 1
    np.testing.assert_allclose( orignoi + 1, image.noise, rtol=1e-5 )
    # MWV made the good point that this test is robust to integer overflow, so if
    # image.flags rollsover when we set it to origfl + 1, it will do the same in the assert statement.
    image.flags = origfl + 1
    np.testing.assert_array_equal( origfl + 1, image.flags)

    with pytest.raises( TypeError, match="Data must be a 2d numpy array of floats." ):
        image.data = 'cheese'
    with pytest.raises( TypeError, match="Data must be a 2d numpy array of floats." ):
        image.data = origfl
    with pytest.raises( TypeError, match="Data must be a 2d numpy array of floats." ):
        image.data = np.array( [1., 2., 3.] )

    with pytest.raises( TypeError, match="Noise must be a 2d numpy array of floats." ):
        image.noise = 'cheese'
    with pytest.raises( TypeError, match="Noise must be a 2d numpy array of floats." ):
        image.noise = origfl
    with pytest.raises( TypeError, match="Noise must be a 2d numpy array of floats." ):
        image.noise = np.array( [1., 2., 3.] )

    with pytest.raises( TypeError, match="Flags must be a 2d numpy array of integers." ):
        image.flags = origim
    with pytest.raises( TypeError, match="Flags must be a 2d numpy array of integers." ):
        image.flags = np.array( [1, 2, 3] )

    # Also test self.free().
    image.free()
    assert image._data is None
    assert image._noise is None
    assert image._flags is None


def test_romandatamodelimage_needscrdswcs( ricksim_image_and_truthtab ):
    # Also tests RDM_CRDS_GWCS, which is the whole raison d'etre for RomanDataModelImage_NeedsCRDSWCS
    image, truth = ricksim_image_and_truthtab

    calcx, calcy = image.get_wcs().world_to_pixel( truth.ra, truth.dec )
    dx = calcx - truth.x_det
    dy = calcy - truth.y_det
    dpos = np.sqrt( dx*dx + dy*dy )

    assert dpos.mean() == pytest.approx( 0., abs=0.001 )
    assert dpos.std() == pytest.approx( 0.01, abs=0.01 )
    assert dx.mean() == pytest.approx( 0., abs=0.001 )
    assert dx.std() == pytest.approx( 0.01, abs=0.01 )
    assert dy.mean() == pytest.approx( 0., abs=0.001 )
    assert dy.std() == pytest.approx( 0.01, abs=0.01 )
