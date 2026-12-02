import uuid
import pytest

from snappl.db.db import DiaSource

from basetest import BaseTestDB


class TestDiaSource( BaseTestDB ):

    @pytest.fixture
    def basetest_setup( self, stupid_object, prov_factory, bogus_image_factory ):
        srcprov = prov_factory( 'test_diasource_diasource' )
        improv = prov_factory( 'test_diasource_image' )
        ref_image = bogus_image_factory( improv.id, mjd=60000. )
        new1_image = bogus_image_factory( improv.id, mjd=60030. )
        new2_image = bogus_image_factory( improv.id, mjd=60035. )
        new3_image = bogus_image_factory( improv.id, mjd=60040. )

        self.cls = DiaSource
        self.columns = set( [
            'id', 'provenance_id', 'diaobject_id', 'image_id', 'template_id', 'science_x', 'science_y', 'created_at',
            'template_local_bkg',
            'template_local_bkg_std',
            'template_square_1_flux',
            'template_square_1_flux_err',
            'template_square_1_snr',
            'template_square_3_flux',
            'template_square_3_flux_err',
            'template_square_3_snr',
            'template_square_5_flux',
            'template_square_5_flux_err',
            'template_square_5_snr',
            'template_square_1_over_3',
            'template_square_3_over_5',
            'template_square_peak_3_flux',
            'template_square_peak_3_over_3',
            'template_moment_t',
            'template_moment_e',
            'template_aper_r2_flux',
            'template_aper_r2_flux_err',
            'template_aper_r2_snr',
            'template_aper_r2_npix_valid',
            'template_aper_r3_flux',
            'template_aper_r3_flux_err',
            'template_aper_r3_snr',
            'template_aper_r3_npix_valid',
            'template_aper_r5_flux',
            'template_aper_r5_flux_err',
            'template_aper_r5_snr',
            'template_aper_r5_npix_valid',
            'template_peak',
            'template_peak_snr',
            'template_npix_nonfinite_in_aperture',
            'template_flags_center',
            'template_flags_or',
            'template_flags_npix_any',
            'template_flags_npix_bad',
            'template_flags_npix',
            'science_in_bounds',
            'science_local_bkg',
            'science_local_bkg_std',
            'science_square_1_flux',
            'science_square_1_flux_err',
            'science_square_1_snr',
            'science_square_3_flux',
            'science_square_3_flux_err',
            'science_square_3_snr',
            'science_square_5_flux',
            'science_square_5_flux_err',
            'science_square_5_snr',
            'science_square_1_over_3',
            'science_square_3_over_5',
            'science_square_peak_3_flux',
            'science_square_peak_3_over_3',
            'science_moment_t',
            'science_moment_e',
            'science_aper_r2_flux',
            'science_aper_r2_flux_err',
            'science_aper_r2_snr',
            'science_aper_r2_npix_valid',
            'science_aper_r3_flux',
            'science_aper_r3_flux_err',
            'science_aper_r3_snr',
            'science_aper_r3_npix_valid',
            'science_aper_r5_flux',
            'science_aper_r5_flux_err',
            'science_aper_r5_snr',
            'science_aper_r5_npix_valid',
            'science_peak',
            'science_peak_snr',
            'science_npix_nonfinite_in_aperture',
            'science_flags_center',
            'science_flags_or',
            'science_flags_npix_any',
            'science_flags_npix_bad',
            'science_flags_npix'
        ] )
        # Actually, most of the columns are safe to modify, but this is what we'll use in tests
        self.safe_to_modify = [ 'template_local_bkg', 'template_local_bkg_std',
                                'science_square_1_flux', 'science_square_1_flux_err',
                                'science_flags_center', 'science_flags_npix' ]
        self.uniques = []
        self.obj1 = DiaSource( id=uuid.uuid4(),
                               provenance_id=srcprov.id,
                               diaobject_id=stupid_object,
                               image_id=new1_image.id,
                               science_x=1024.,
                               science_y=2048.,
                               template_id=ref_image.id,
                               template_local_bkg=1024.,
                               template_local_bkg_std=64.,
                               science_square_1_flux=64738.,
                               science_square_1_flux_err=251.,
                               science_flags_center=64,
                               science_flags_npix=128
                              )
        self.dict1 = { k: getattr( self.obj1, k ) for k in self.columns if hasattr( self.obj1, k ) }
        self.obj2 = DiaSource( id=uuid.uuid4(),
                               provenance_id=srcprov.id,
                               diaobject_id=stupid_object,
                               image_id=new2_image.id,
                               science_x=256.,
                               science_y=512.,
                               template_id=ref_image.id,
                               template_local_bkg=4.,
                               template_local_bkg_std=8.,
                               science_square_1_flux=15.,
                               science_square_1_flux_err=16.,
                               science_flags_center=23,
                               science_flags_npix=42
                              )
        self.dict2 = { k: getattr( self.obj2, k ) for k in self.columns if hasattr( self.obj2, k ) }
        self.dict3 = { 'id': uuid.uuid4(),
                       'provenance_id': srcprov.id,
                       'diaobject_id': stupid_object,
                       'image_id': new3_image.id,
                       'template_id': ref_image.id,
                       'science_x': 64.,
                       'science_y': 128.,
                       'template_local_bkg': 1701.,
                       'template_local_bkg_std': 74205.,
                       'science_square_1_flux': 74656.,
                       'science_square_1_flux_err': 1864.,
                       'science_flags_center': 0x1701a,
                       'science_flags_npix': 0x1701d
                      }
