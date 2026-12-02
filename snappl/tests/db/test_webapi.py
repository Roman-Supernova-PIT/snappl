import pytest
import time
import uuid

import numpy as np
from psycopg import sql

from snappl.db.db import DBCon
from snappl.provenance import Provenance
from snappl.imagecollection import ImageCollection
from snappl.image import Image
from snappl.diaobject import DiaObject
from snappl.utils import asUUID


def test_create_get_provenance( dbclient ):
    wayupstream = Provenance( process="proc0", major=1, minor=0 )
    upstream2 = Provenance( process="proc1", major=42, minor=13 )
    upstream1 = Provenance( process="proc2", major=64, minor=128, upstreams=[ wayupstream ] )
    upstream1a = Provenance( process="proc2", major=256, minor=128, upstreams=[ wayupstream ] )
    downstream = Provenance( process="proc3", major=23, minor=64738,
                                            upstreams=[ upstream1, upstream2 ] )
    try:
        wayupstreamdict = wayupstream.spec_dict()
        wayupstreamdict.update( { 'id': str(wayupstream.id), 'tag': 'kitten' } )
        upstream2dict = upstream2.spec_dict()
        upstream2dict.update( { 'id': str(upstream2.id), 'tag': 'foo' } )
        upstream1dict = upstream1.spec_dict()
        upstream1dict.update( { 'id': str(upstream1.id), 'tag': 'foo' } )
        upstream1adict = upstream1a.spec_dict()
        upstream1adict.update( { 'id': str(upstream1a.id), 'tag': 'bar' } )
        downstreamdict = downstream.spec_dict()
        downstreamdict.update( { 'id': str(downstream.id), 'tag': 'foo' } )

        for d in [ wayupstreamdict, upstream2dict, upstream1dict, upstream1adict, downstreamdict ]:
            res = dbclient.send( "createprovenance", d )
            assert res[ "status" ] == "ok"
            assert res[ "provenance_id" ] == d[ "id" ]

        for newprov in [ dbclient.send( f"getprovenance/{downstream.id}" ),
                         dbclient.send( "getprovenance/foo/proc3" ) ]:
            assert set( u['id'] for u in newprov['upstreams'] ) == { str(upstream1.id), str(upstream2.id) }
            for u in newprov['upstreams']:
                if u['id'] == str( upstream1.id ):
                    assert set( p['id'] for p in u['upstreams'] ) == { str(wayupstream.id) }
            for k, v in newprov.items():
                assert ( k == 'upstreams' ) or ( downstreamdict[k] == v )

        res = dbclient.send( "provenancesfortag/foo" )
        assert isinstance( res, list )
        assert set( r['id'] for r in res ) == set( str(i) for i in [ upstream2.id, upstream1.id, downstream.id ] )

        res = dbclient.send( f"tagprovenance/kaglorky/proc3/{downstream.id}" )
        assert res['status'] == 'ok'
        res = dbclient.send( "provenancesfortag/foo" )
        assert str(downstream.id) in [ r['id'] for r in res ]
        res = dbclient.send( "provenancesfortag/kaglorky" )
        assert set( r['id'] for r in res ) == { str(downstream.id) }

        # Test the null operation tagging where a tag already exists
        res = dbclient.send( f"tagprovenance/kaglorky/proc3/{downstream.id}" )
        res = dbclient.send( "provenancesfortag/kaglorky" )
        assert set( r['id'] for r in res ) == { str(downstream.id) }

        # Can't tag a provenance where the process is already tagged as such
        t0 = time.perf_counter()
        with pytest.raises( RuntimeError, match=( '^Error response from server.*already exists a provenance' ), ):
            res = dbclient.send( f"tagprovenance/kaglorky/proc3/{wayupstream.id}", retries=1 )
        assert time.perf_counter() - t0 < 0.2

        # But can replace it if we tell it to
        res = dbclient.send( f"tagprovenance/kaglorky/proc3/{wayupstream.id}/1")
        res = dbclient.send( "provenancesfortag/kaglorky" )
        assert set( r['id'] for r in res ) == { str(wayupstream.id) }

    finally:
        with DBCon() as con:
            con.execute( "DELETE FROM provenance_tag WHERE tag IN ('kitten', 'foo', 'bar', 'kaglorky')" )
            subdict = {'prov': [ wayupstream.id, upstream2.id, upstream1.id, upstream1a.id, downstream.id ]}
            con.execute( "DELETE FROM provenance_upstream "
                         "WHERE downstream_id=ANY(%(prov)s) OR upstream_id=ANY(%(prov)s)",
                         subdict )
            con.execute( "DELETE FROM provenance WHERE id=ANY(%(prov)s)", subdict )

            con.commit()


def test_save_get_find_images( dbclient ):
    improv = None
    images = []
    try:
        improv = Provenance( process="test_load_image", major=1, minor=0 )
        improv.save_to_db()

        curim = Image.find_images( provenance=improv )
        assert len(curim) == 0

        # We want to make a bunch of images so we can both test inserting and getting them, but
        #   also so we can test searching for them.  We'll do this by listing a series of ra/dec,
        #   and then just incrementing mjd, observation_id, etc.

        scalist = [ 1, 2 ]
        bandlist = [ 'r', 'i' ]
        ralist = [ 180.0, 180.1, 180.5, 200.0, 200.5 ]
        declist = [ -10.0, -10.1, -10.0, 32.0, 40.0 ]
        mjd0 = 60000.
        dmjd = 10.
        obs_id0 = 1
        dobs_id = 1

        scadex = 0
        banddex = 0
        mjd = mjd0
        obs_id = obs_id0
        for i, ( ra, dec ) in enumerate( zip( ralist, declist ) ):
            im = Image( id=uuid.uuid4(), filepath=f'image_{i}', provenance_id=improv.id, width=1024, height=1024,
                        observation_id=str(obs_id), sca=scalist[scadex], band=bandlist[banddex],
                        ra=ra, dec=dec,
                        ra_corner_00=ra-0.2, ra_corner_01=ra-0.2, ra_corner_10=ra+0.2, ra_corner_11=ra+0.2,
                        dec_corner_00=dec-0.2, dec_corner_01=dec+0.2, dec_corner_10=dec-0.2, dec_corner_11=dec+0.2,
                        mjd=mjd, exptime=600, format=1 )
            # Have to hack position angle since there will be no wcs to get
            im._position_angle = 0.
            images.append( im )
            im.save_to_db()
            scadex += 1
            if scadex >= len( scalist ):
                scadex = 0
            banddex += 1
            if banddex >= len( bandlist ):
                banddex = 0
            obs_id += dobs_id
            mjd += dmjd


        def compare_images( ims1, ims2 ):
            assert len(ims1) == len(ims2)
            # Don't assume anything about the order in which the images were returned
            im2dexofim1 = []
            for im1dex in range( len(ims1) ):
                dex = [ i for i in range(len(ims2)) if ims2[i].id == ims1[im1dex].id ]
                assert len(dex) == 1
                im2dexofim1.append( dex[0] )
            for im1dex in range( len(ims1) ):
                for eqprop in [ 'id', 'filepath', 'provenance_id', 'width', 'height', '_format',
                                'observation_id', 'sca', 'band' ]:
                    assert getattr( ims1[im1dex], eqprop ) == getattr( ims2[im2dexofim1[im1dex]], eqprop )
                for approxprop in [ 'ra', 'dec', 'ra_corner_00', 'ra_corner_01', 'ra_corner_10', 'ra_corner_11',
                                    'dec_corner_00', 'dec_corner_01', 'dec_corner_10', 'dec_corner_11',
                                    'mjd', 'exptime' ]:
                    assert ( getattr( ims1[im1dex], approxprop ) ==
                             pytest.approx( getattr( ims2[im2dexofim1[im1dex]], approxprop ), rel=1e-7 ) )

        foundimg = Image.get_image( images[0].id )
        compare_images( images[:1], [foundimg] )

        foundimgs = Image.find_images( provenance=improv )
        compare_images( images, foundimgs )

        # TODO -- write more tests to make sure the right things are found when more criteria are given

        # Now try to bulk insert the images.  Remove them first so we can put them back in.
        with DBCon() as con:
            con.execute( "DELETE FROM l2image WHERE id=ANY(%(ids)s)", { 'ids': [ i.id for i in images ] } )
            con.commit()
        curim = Image.find_images( provenance=improv )
        assert len(curim) == 0

        Image.bulk_save_to_db( images )
        foundimgs = Image.find_images( provenance=improv )
        compare_images( images, foundimgs )

        # Make sure we get an error if we try to save an image that's already in the database
        with pytest.raises( RuntimeError, match="Error response from server: duplicate key value" ):
            images[0].save_to_db()

        # Make sure we get an error if we try to bulk save images already in the database
        # (TODO: another test where one is in, the other isn't; make sure neither get saved.)
        with pytest.raises( RuntimeError, match=( "Error response from server: Got an exception trying "
                                                  "to bulk insert images: duplicate key value" ) ):
            Image.bulk_save_to_db( images )

        # Make sure we get an error if the provenance id is wrong
        with DBCon() as con:
            con.execute( "DELETE FROM l2image WHERE id=ANY(%(ids)s)", { 'ids': [ i.id for i in images ] } )
            con.commit()
        curim = Image.find_images( provenance=improv )
        assert len(curim) == 0

        images[0].provenance_id = uuid.uuid4()
        with pytest.raises( RuntimeError, match=( "Error response from server: insert or update on table .* "
                                                  "violates foreign key constraint" ) ):
            images[0].save_to_db()

        with pytest.raises( RuntimeError, match=( "Error response from server: Got an exception trying "
                                                  "to bulk insert images: insert or update on table .* "
                                                  "violates foreign key constraint" ) ):
            Image.bulk_save_to_db( images )

    finally:
        with DBCon() as con:
            if len(images) > 0:
                con.execute( "DELETE FROM l2image WHERE id=ANY(%(ids)s)", { 'ids': [ i.id for i in images ] } )
            if improv is not None:
                con.execute( "DELETE FROM provenance WHERE id=%(id)s", { 'id': improv.id } )
            con.commit()


def test_diaobject( dbclient ):
    nukes = []
    try:
        objprov = Provenance( 'test_diaobject', 0, 0, params={ 'test_webapy.py': 'test_diaobject' } )
        objprov.save_to_db()
        nukes.append( ('provenance', objprov.id) )

        obj = DiaObject( provenance_id=objprov.id, ra=42., dec=-13., name='OMGTEST', mjd_discovery=60000.,
                         properties={'foo': 'bar', 'baz': 'qux'} )
        postdata = { k: getattr(obj, k) for k in [ 'ra', 'dec', 'name', 'mjd_discovery', 'properties' ] }
        postdata['provenance_id'] = str( obj.provenance_id )
        result = dbclient.send( "savediaobject", json=postdata )
        nukes.append( ('diaobject', asUUID(result['id'])) )
        assert obj.ra == pytest.approx( result['ra'], abs=1e-6 )
        assert obj.dec == pytest.approx( result['dec'], abs=1e-6 )
        assert obj.mjd_discovery == pytest.approx( result['mjd_discovery'], abs=1e-4 )
        assert obj.name == result['name']
        assert obj.properties == result['properties']
        assert obj.iauname is None
        assert obj.mjd_peak is None
        assert obj.mjd_start is None
        assert obj.mjd_end is None
        obj.id = asUUID( result['id'] )

        # Make sure that if we try to save the same object again, we get the original one back
        newobj = DiaObject( provenance_id=obj.provenance_id, ra=obj.ra, dec=obj.dec + 0.05/3600.,
                            name='Different Object... NOT', mjd_discovery=64738., properties={'quux': 'corge'} )
        postdata = { k: getattr(newobj, k) for k in [ 'ra', 'dec', 'name', 'mjd_discovery', 'properties' ] }
        postdata['provenance_id'] = str( newobj.provenance_id )
        postdata['duplicate_ok'] = True
        result = dbclient.send( "savediaobject", json=postdata )
        assert str(obj.id) == result['id']
        assert obj.ra == pytest.approx( result['ra'], abs=1e-6 )
        assert obj.dec == pytest.approx( result['dec'], abs=1e-6 )
        assert obj.mjd_discovery == pytest.approx( result['mjd_discovery'], abs=1e-4 )
        assert obj.name == result['name']
        assert obj.properties == result['properties']
        assert obj.iauname is None
        assert obj.mjd_peak is None
        assert obj.mjd_start is None
        assert obj.mjd_end is None

        # Make sure we get an error if dupliate_ok is not true
        postdata['duplicate_ok'] = False
        result = dbclient.send( "savediaobject", json=postdata )

        # See if we can get the object we just saved
        gotten = dbclient.send( f"getdiaobject/{obj.id}" )
        assert obj.ra == pytest.approx( gotten['ra'], abs=1e-6 )
        assert obj.dec == pytest.approx( gotten['dec'], abs=1e-6 )
        assert obj.mjd_discovery == pytest.approx( gotten['mjd_discovery'], abs=1e-4 )
        assert obj.name == gotten['name']
        assert obj.properties == gotten['properties']
        assert obj.iauname is None
        assert obj.mjd_peak is None
        assert obj.mjd_start is None
        assert obj.mjd_end is None

        # TODO : test trying to save a different object with an existing ID; should get a postgres error back

        # TODO TEST finddiaobjects

    finally:
        # clean up
        # Revere the nukes list so that table rows are deleted in opposite order from creation.
        #   (That should dodge any ON DELETE RESTRICT constraints.)
        nukes.reverse()
        with DBCon() as dbcon:
            for nuke in nukes:
                dbcon.execute( sql.SQL( "DELETE FROM {table} WHERE id={_id}" )
                               .format( table=sql.Identifier(nuke[0]), _id=nuke[1] ) )
            dbcon.commit()


def test_diasource( prov_factory, bogus_image_factory, dbclient ):
    objprov = prov_factory( 'test_webapi_test_diasource_diaobject' )
    improv = prov_factory( 'test_webapi_test_diasource_image' )
    srcprov = prov_factory( 'test_webapi_test_diasource_diasource',
                            upstreams=[objprov, improv],
                            tag='test_webapi.py_test_diasource' )
    nukes = []
    try:
        obj = DiaObject( provenance_id=objprov.id, ra=42., dec=-13., name='OMGTEST', mjd_discovery=60000.,
                         properties={'foo': 'bar', 'baz': 'qux'} )
        obj.save_object()
        nukes.append( ('diaobject', obj.id) )

        refim = bogus_image_factory( improv.id, mjd=60000., ra=42, dec=-13. )
        newim1 = bogus_image_factory( improv.id, mjd=60050., ra=42., dec=-13. )
        newim2 = bogus_image_factory( improv.id, mjd=60070., ra=42., dec=-13. )

        src1 = { 'provenance_id': str(srcprov.id),
                 'diaobject_id': str(obj.id),
                 'image_id': str(newim1.id),
                 'template_id': str(refim.id),
                 'science_x': 2048.,
                 'science_y': 2048.,
                 'template_local_bkg': 42.,
                 'science_square_5_snr': 64738.
                }
        src2 = { 'provenance_id': str(srcprov.id),
                 'diaobject_id': str(obj.id),
                 'image_id': str(newim2.id),
                 'template_id': str(refim.id),
                 'science_x': 2048.,
                 'science_y': 2048.,
                 'template_moment_t': 3.14159265359,
                 'science_aper_r2_flux_err': 2.7182818
                }
        src3 = src1.copy()
        src3['template_local_bkg'] *= 1.01
        src4 = src1.copy()
        src4['science_x'] = 2048.2

        res1 = dbclient.send( "savediasource", json=src1 )
        nukes.append( ('diasource', res1['id']) )
        src1['id'] = res1['id']
        assert all( src1[k] == res1[k] for k in ( 'provenance_id', 'diaobject_id', 'image_id', 'template_id' ) )
        assert all( src1[k] == pytest.approx( res1[k], rel=1e-6 )
                    for k in ( 'science_x', 'science_y', 'template_local_bkg', 'science_square_5_snr' ) )
        assert res1['science_in_bounds']
        assert all( res1[k] is None for k in res1.keys()
                    if k not in src1.keys() and k not in ('created_at', 'science_in_bounds') )

        found1 = dbclient.send( f"getdiasource/{res1['id']}" )
        # OK, we're doing == here even though there are float columns, because res1 and found1
        #   should have gone through ~the same code paths.  (Postgres→psycopg→json encode→http→json decode.)
        #   As such, floating point roundoff should work the same way in both cases.
        assert found1 == res1

        res2 = dbclient.send( "savediasource", json=src2 )
        assert res2['id'] != res1['id']
        nukes.append( ('diasource', res2['id']) )
        src2['id'] = res2['id']
        assert all( src2[k] == res2[k] for k in ( 'provenance_id', 'diaobject_id', 'image_id', 'template_id' ) )
        assert all( src2[k] == pytest.approx( res2[k], rel=1e-6 )
                    for k in ( 'science_x', 'science_y', 'template_moment_t', 'science_aper_r2_flux_err' ) )
        assert res2['science_in_bounds']
        assert all( res2[k] is None for k in res2.keys()
                    if k not in src2.keys() and k not in ('created_at', 'science_in_bounds') )

        # Make sure that if we try to save something existing, we get an exception
        with pytest.raises( RuntimeError, match=r"^Error response from server: Error, diasource already exists." ):
            _ = dbclient.send( "savediasource", json=src3 )

        # Make sure that if we try to save something inconsistent with exist_ok, we get an exception
        sendjson = src3.copy()
        sendjson['exist_ok'] = True
        with pytest.raises( RuntimeError, match=( r"^Error response from server: Error, an inconsistent "
                                                  r"diasource already exists." ) ):
            _ = dbclient.send( "savediasource", json=sendjson )

        # Make sure we get the original source back if we set verify=False
        sendjson['verify'] = False
        res3 = dbclient.send( "savediasource", json=sendjson )
        assert res3 == res1
        assert res3['template_local_bkg'] != pytest.approx( src3['template_local_bkg'], rel=1e-4 )

        # There should be two total sources in the database with this prov id
        with DBCon() as dbcon:
            rows, _cols = dbcon.execute( sql.SQL( "SELECT COUNT(id) FROM diasource WHERE provenance_id={p}" )
                                         .format( p=srcprov.id ) )
            assert len(rows) == 1
            assert rows[0][0] == 2

        # Try to pull down all (all two!) of the sources at once

        ltcv = dbclient.send( f"getdiasourcesfordiaobject/{srcprov.id}/{obj.id}" )
        assert isinstance( ltcv, dict )
        assert all( isinstance( v, list ) for v in ltcv.values() )
        assert all( len(v) == 2 for v in ltcv.values() )
        assert ltcv['mjd'][0] == pytest.approx( newim1.mjd, abs=1e-4 )
        assert ltcv['band'][0] == newim1.band
        assert ltcv['mjd'][1] == pytest.approx( newim2.mjd, abs=1e-4 )
        assert ltcv['band'][1] == newim2.band
        assert all( src1[k] == ltcv[k][0] for k in ( 'provenance_id', 'diaobject_id', 'image_id', 'template_id' ) )
        assert all( src1[k] == pytest.approx( ltcv[k][0], rel=1e-6 )
                    for k in ( 'science_x', 'science_y', 'template_local_bkg', 'science_square_5_snr' ) )
        assert ltcv['science_in_bounds'][0]
        assert all( ltcv[k][0] is None for k in ltcv.keys()
                    if k not in src1.keys() and k not in ('created_at', 'science_in_bounds', 'mjd', 'band') )
        assert all( src2[k] == ltcv[k][1] for k in ( 'provenance_id', 'diaobject_id', 'image_id', 'template_id' ) )
        assert all( src2[k] == pytest.approx( ltcv[k][1], rel=1e-6 )
                    for k in ( 'science_x', 'science_y', 'template_moment_t', 'science_aper_r2_flux_err' ) )
        assert ltcv['science_in_bounds'][1]
        assert all( ltcv[k][1] is None for k in ltcv.keys()
                    if k not in src2.keys() and k not in ('created_at', 'science_in_bounds', 'mjd', 'band') )

        # Now try to get it by provenance tag
        tagltcv = dbclient.send( f"getdiasourcesfordiaobject/test_webapi.py_test_diasource"
                                 f"/test_webapi_test_diasource_diasource/{obj.id}" )
        assert tagltcv == ltcv

    finally:
        nukes.reverse()
        with DBCon() as dbcon:
            for nuke in nukes:
                dbcon.execute( sql.SQL( "DELETE FROM {table} WHERE id={i}" ).
                               format( table=sql.Identifier(nuke[0]), i=nuke[1] ) )
            dbcon.commit()


# TODO : update this test to not use ou2024 images.
# (But, for now, this is to just get this done.)
def test_diaforcedsource( loaded_ou2024_test_l2images, loaded_ou2024_test_diaobjects, dbclient ):
    prov = None
    photids = []
    try:
        dobj = DiaObject.find_objects( provenance_tag='dbou2024_test', process='import_ou2024_diaobjects',
                                       name='20172782', dbclient=dbclient )
        dobj = dobj[0]
        imcol = ImageCollection.get_collection( provenance_tag='dbou2024_test', process='import_ou2024_l2images',
                                                dbclient=dbclient )
        images = imcol.find_images( ra=dobj.ra, dec=dobj.dec, order_by='mjd', dbclient=dbclient )

        template_id = images[0].id
        imids = [ i.id for i in images[1:] ]

        rng = np.random.default_rng()
        fluxen = rng.uniform( low=10., high=10000., size=(len(imids),) )
        dfluxen = np.sqrt( 20.**2 + fluxen )

        prov = Provenance( process="fake_lightcurve", major=0, minor=1, params={"fake": True},
                           upstreams=[ Provenance.get_by_id( images[0].provenance_id ),
                                       Provenance.get_by_id( dobj.provenance_id ) ] )
        prov.save_to_db( tag='test_diaforcedsource' )

        # TODO : test with diaobject_position
        for imid, flux, dflux in zip( imids, fluxen, dfluxen ):
            res = dbclient.send( "savediaforcedsource",
                                 { 'provenance_id': str(prov.id),
                                   'diaobject_id': str(dobj.id),
                                   'diaobject_position_id': None,
                                   'image_id': str(imid),
                                   'template_id': str(template_id),
                                   'flux': flux,
                                   'dflux': dflux } )
            photids.append( asUUID( res['id'] ) )
            assert res['provenance_id'] == str( prov.id )
            assert res['diaobject_id'] == str( dobj.id )
            assert res['diaobject_position_id'] is None
            assert res['image_id'] == str( imid )
            assert res['template_id'] == str( template_id )
            assert res['flux'] == pytest.approx( flux, abs=0.1, rel=1e-6 )
            assert res['dflux'] == pytest.approx( dflux, abs=0.1, rel=1e-6 )

        # Make sure they got written
        with DBCon( dictcursor=True ) as dbcon:
            rows = dbcon.execute( "SELECT COUNT(*) AS n FROM diaforcedsource" )
            tot_n_diaforcedsource = rows[0]['n']
            for photid, imid, flux, dflux in zip( photids, imids, fluxen, dfluxen ):
                rows = dbcon.execute( sql.SQL( "SELECT * FROM diaforcedsource WHERE id={pid}" )
                                      .format( pid=photid ) )
                assert len(rows) == 1
                row = rows[0]
                assert row['id'] == photid
                assert row['provenance_id'] == prov.id
                assert row['diaobject_id'] == dobj.id
                assert row['diaobject_position_id'] is None
                assert row['image_id'] == imid
                assert row['template_id'] == template_id
                assert row['flux'] == pytest.approx( flux, abs=0.1, rel=1e-6 )
                assert row['dflux'] == pytest.approx( dflux, abs=0.1, rel=1e-6 )

        # Set up base POST parameters for several following tests

        senddict = { 'provenance_id': str(prov.id),
                     'diaobject_id': str(dobj.id),
                     'diaobject_position_id': None,
                     'image_id': str(imids[0]),
                     'template_id': str(template_id),
                     'flux': fluxen[0],
                     'dflux': dfluxen[0]
                    }

        # Test writing an existing photometry point
        with pytest.raises( RuntimeError, match=( "Error response from server: "
                                                  "Error, diaforcedsource already exists." ) ):
            dbclient.send( "savediaforcedsource", senddict )

        # Now test exist_ok True with legiitimate matches and mismatches
        with DBCon() as dbcon:
            for atol, rtol in zip( [ None, 10. ], [ None, 'default', 1e-6, 1e-2 ] ):
                for val, err in ( (False, True), (True, False), (True, True) ):
                    mungabsflux = 0.
                    mungabsdflux = 0.
                    mungrelflux = 0.
                    mungreldflux = 0.
                    defaultrtol = ( rtol == 'default' )
                    rtol = 1e-6 if defaultrtol else rtol
                    if val:
                        mungabsflux = 0. if atol is None else atol
                        mungrelflux = fluxen[0] * ( 1e-6 if rtol is None else rtol )
                    if err:
                        mungabsflux = 0. if atol is None else atol
                        mungrelflux = dfluxen[0] * ( 1e-6 if rtol is None else rtol )

                    for ( mungflux, mungdflux ) in [ ( mungabsflux, mungabsdflux ),
                                                     ( mungrelflux, mungreldflux ),
                                                     ( mungabsflux + mungabsdflux, mungrelflux + mungreldflux ) ]:
                        for fac in [ 0.25, 1.5 ]:
                            # OMG it's a four-loop
                            thissend = senddict | { 'flux': fluxen[0] + mungflux * fac,
                                                    'dflux': dfluxen[0] + mungdflux * fac,
                                                    'exist_ok': True,
                                                    'atol': atol
                                                   }
                            if not defaultrtol:
                                thissend['rtol'] = rtol

                            if ( ( ( atol is None ) or ( thissend['flux'] - fluxen[0] <= atol ) )
                                 and
                                 ( ( rtol is None ) or ( thissend['flux'] - fluxen[0]
                                                         <= np.fabs( fluxen[0] * rtol ) ) )
                                 and
                                 ( ( atol is None ) or ( thissend['dflux'] - dfluxen[0] <= atol ) )
                                 and
                                 ( ( rtol is None ) or ( thissend['dflux'] - dfluxen[0]
                                                         <= np.fabs( dfluxen[0] * rtol ) ) )
                                ):
                                # If within tolerances, save should "work", but nothing is saved and
                                #   we get back what was in the database.
                                res = dbclient.send( "savediaforcedsource", thissend )
                                assert res['flux'] == pytest.approx( fluxen[0], abs=0.1, rel=1e-6 )
                                assert res['dflux'] == pytest.approx( dfluxen[0], abs=0.1, rel=1e-6 )
                                assert ( thissend['flux'] - res['flux'] ) == pytest.approx( mungflux * fac, abs=0.1 )
                                assert ( thissend['dflux'] - res['dflux'] ) == pytest.approx( mungdflux * fac, abs=0.1 )
                                rows, _cols = dbcon.execute( "SELECT COUNT(*) FROM diaforcedsource" )
                                assert rows[0][0] == tot_n_diaforcedsource

                            else:
                                # If outside tolerances, there should be an error
                                with pytest.raises( RuntimeError, match=( r"^Error response from server: "
                                                                          r"Error, a photometry point already exists "
                                                                          r"with flux/dflux within tolerances;" ) ):
                                    dbclient.send( "savediaforcedsource", thissend )


        # Test getting a photometry point
        for photid, imid, flux, dflux in zip( photids, imids, fluxen, dfluxen ):
            res = dbclient.send( f"getdiaforcedsource/{photid}" )
            assert res['id'] == str( photid )
            assert res['provenance_id'] == str( prov.id )
            assert res['diaobject_id'] == str( dobj.id )
            assert res['diaobject_position_id'] is None
            assert res['image_id'] == str( imid )
            assert res['template_id'] == str( template_id )
            assert res['flux'] == pytest.approx( flux, abs=0.1, rel=1e-6 )
            assert res['dflux'] == pytest.approx( dflux, abs=0.1, rel=1e-6 )

        # Test getting a lightcurve
        for ids in ( False, True ):
            expected_keys = { 'mjd', 'band', 'flux', 'dflux' }
            if ids:
                expected_keys = expected_keys.union( { 'id', 'image_id', 'template_id', 'diaobject_position_id' } )

            for sends in [ f"{prov.id}/{dobj.id}", f"test_diaforcedsource/fake_lightcurve/{dobj.id}" ]:
                if ids:
                    res = dbclient.send( f"getdiaforcedsourceltcv/{sends}", { 'include_ids': True } )
                else:
                    res = dbclient.send( f"getdiaforcedsourceltcv/{sends}" )
                assert set( res.keys() ) == expected_keys
                assert len( res['mjd'] ) == 7
                assert all ( r == pytest.approx( i.mjd, abs=0.001 ) for r, i in zip( res['mjd'], images[1:] ) )
                assert all ( r == i.band for r, i in zip( res['band'], images[1:] ) )
                assert all ( r == pytest.approx( f, abs=0.1, rel=1e-6 ) for r, f in zip( res['flux'], fluxen ) )
                assert all ( r == pytest.approx( df, abs=0.1, rel=1e-6 ) for r, df in zip( res['dflux'], dfluxen ) )
                if ids:
                    assert all( r == str(p) for r, p in zip( res['id'], photids ) )
                    assert all( r == str(i.id) for r, i in zip( res['image_id'], images[1:] ) )
                    assert all( r == str(template_id) for r in res['template_id'] )
                    assert all( r is None for r in res['diaobject_position_id'] )

    finally:
        with DBCon() as dbcon:
            if len(photids) > 0:
                dbcon.execute( sql.SQL( "DELETE FROM diaforcedsource WHERE id=ANY(ARRAY[{ids}])" )
                               .format( ids=sql.SQL(",").join( photids ) ) )
            if prov is not None:
                dbcon.execute( sql.SQL( "DELETE FROM provenance_tag WHERE provenance_id={provid}" )
                               .format( provid=prov.id ) )
                dbcon.execute( sql.SQL( "DELETE FROM provenance WHERE id={provid}" )
                               .format( provid=prov.id ) )
            dbcon.commit()
