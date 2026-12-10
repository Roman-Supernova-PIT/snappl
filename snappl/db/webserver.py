__all__ = [ 'setup_flask_app' ]

import io
import re
import uuid
import pathlib
import textwrap

import flask
import flask_session
from psycopg import sql
from psycopg.types.json import Jsonb
import numpy as np
import pandas

from rkwebutil import rkauth_flask

from snappl.config import Config
from snappl.db import db
from snappl.db.baseview import BaseView
from snappl.logger import SNLogger
from snappl.utils import asUUID


# ======================================================================

def setup_flask_app( application ):
    global urls

    application.config.from_mapping(
        SECRET_KEY=Config.get().value( 'system.webserver.flask_secret_key' ),
        SESSION_COOKIE_PATH='/',
        SESSION_TYPE='filesystem',
        SESSION_PERMANENT=True,
        SESSION_USE_SIGNER=True,
        SESSION_FILE_DIR=Config.get().value( 'system.webserver.sessionstore' ),
        SESSION_FILE_THRESHOLD=1000,
    )

    _server_session = flask_session.Session( application )

    dbhost, dbport, dbname, dbuser, dbpasswd = db.get_connect_info()
    rkauth_flask.RKAuthConfig.setdbparams(
        db_host=dbhost,
        db_port=dbport,
        db_name=dbname,
        db_user=dbuser,
        db_password=dbpasswd,
        email_from = Config.get().value( 'system.webserver.emailfrom' ),
        email_subject = 'roman-snpit-db password reset',
        email_system_name = 'roman-snpit-db',
        smtp_server = Config.get().value( 'system.webserver.smtpserver' ),
        smtp_port = Config.get().value( 'system.webserver.smtpport' ),
        smtp_use_ssl = Config.get().value( 'system.webserver.smtpusessl' ),
        smtp_username = Config.get().value( 'system.webserver.smtpusername' ),
        smtp_password = Config.get().value( 'system.webserver.smtppassword' )
    )
    application.register_blueprint( rkauth_flask.bp )

    usedurls = {}
    for url, cls in urls.items():
        if url not in usedurls.keys():
            usedurls[ url ] = 0
            name = url
        else:
            usedurls[ url ] += 1
            name = f'{url}.{usedurls[url]}'

        application.add_url_rule (url, view_func=cls.as_view(name), methods=['GET', 'POST'], strict_slashes=False )


# ======================================================================

class MainPage( BaseView ):
    def dispatch_request( self ):
        return flask.render_template( "romansnpitdb.html" )


# ======================================================================

class TestEndpoint( BaseView ):
    # This one is used in one of the snappl tests

    def dispatch_request( self, param=None ):
        resp = { 'param': param }
        if flask.request.is_json:
            resp['json'] = flask.request.json
        return resp


# ======================================================================

class BaseProvenance( BaseView ):
    def get_upstreams( self, prov, dbcon ):
        rows, cols = dbcon.execute( "SELECT p.* FROM provenance p "
                                    "INNER JOIN provenance_upstream u ON u.upstream_id=p.id "
                                    "WHERE u.downstream_id=%(id)s",
                                    { 'id': prov['id'] } )
        if ( rows is None ) or ( len(rows) == 0 ):
            prov[ 'upstreams' ] = []
        else:
            prov[ 'upstreams' ] = [ { cols[i]: row[i] for i in range( len(cols) ) } for row in rows ]
            for prov in prov[ 'upstreams' ]:
                self.get_upstreams( prov, dbcon )
            # Sort prov['upstreams'] by id, because that's the standard we use to make it reproducible
            prov[ 'upstreams' ].sort( key=lambda x: x['id'] )


    def tag_provenance( self, dbcon, tag, process, provid, replace=False ):
        rows, cols = dbcon.execute( "SELECT * FROM provenance_tag WHERE tag=%(tag)s AND process=%(process)s",
                                    { 'tag': tag, 'process': process } )
        if len(rows) > 0:
            if len(rows) > 1:
                raise RuntimeError( f"Database corruption error!  >1 entry with tag {tag} "
                                    f"and process {process}" )
            cols = { c: i for i, c in enumerate(cols) }
            if str(rows[0][cols['provenance_id']]) == str(provid):
                # Hey, right thing is already tagged!
                return
            else:
                if replace:
                    dbcon.execute( "DELETE FROM provenance_tag WHERE tag=%(tag)s AND process=%(process)s",
                                   { 'tag': tag, 'process': process } )
                else:
                    raise RuntimeError( f"Error, there already exists a provenance for tag {tag} and "
                                        f"process {process}" )

        dbcon.execute( "INSERT INTO provenance_tag(tag, process, provenance_id) "
                       "VALUES (%(tag)s, %(proc)s, %(id)s)",
                       { 'tag': tag, 'proc': process, 'id': provid } )
        dbcon.commit()



# ======================================================================

class GetProvenance( BaseProvenance ):
    def do_the_things( self, provid, process=None ):
        with db.DBCon() as con:
            if process is None:
                rows, cols = con.execute( "SELECT * FROM provenance WHERE id=%(id)s", { 'id': provid } )
            else:
                rows, cols = con.execute( "SELECT p.* FROM provenance p "
                                          "INNER JOIN provenance_tag t ON p.id=t.provenance_id "
                                          "WHERE t.process=%(process)s AND t.tag=%(tag)s",
                                          { 'process': process, 'tag': provid } )
            if len(rows) == 0:
                if process is None:
                    return { 'status': f'No such provenance {provid}' }
                else:
                    return { 'status': f'No provenance for tag {provid} and process {process}' }
            if len(rows) > 1:
                return ( f"Database corruption!  More than one provenance {provid}"
                         f"{'' if process is None else f' for process {process}'}!" ), 422
            prov = { cols[i]: rows[0][i] for i in range( len(cols) ) }
            self.get_upstreams( prov, con )

        return prov


# ======================================================================

class CreateProvenance( BaseProvenance ):
    def do_the_things( self ):
        if not flask.request.is_json:
            return "Expected JSON payoad", 422
        data = flask.request.json

        if 'upstreams' in data:
            upstream_ids = [ p['id'] for p in data['upstreams'] ]
            del data['upstreams']
        elif 'upstream_ids' in data:
            upstream_ids = data['upstream_ids']
            del data['upstream_ids']
        else:
            upstream_ids = []

        tag = None
        replace_tag = None
        if 'tag' in data:
            tag = data['tag']
            del data['tag']
        if 'replace_tag' in data:
            replace_tag = data['replace_tag']
            del data['replace_tag']

        existok = False
        if 'exist_ok' in data:
            existok = data['exist_ok']
            del data['exist_ok']

        prov = db.Provenance( **data )
        with db.DBCon() as dbcon:
            rows, _cols = dbcon.execute( "SELECT * FROM provenance WHERE id=%(id)s", { 'id': data['id'] } )
            if len(rows) == 0:
                prov.insert( dbcon=dbcon.con, nocommit=True, refresh=False )
                for uid in upstream_ids:
                    dbcon.execute( "INSERT INTO provenance_upstream(downstream_id,upstream_id) "
                                   "VALUES (%(down)s,%(up)s)",
                                   { 'down': prov.id, 'up': uid } )
            elif not existok:
                return f"Error, provenance {data['id']} already exists", 422

            if tag is not None:
                self.tag_provenance( dbcon, tag, data['process'], data['id'], replace=replace_tag )

            dbcon.commit()

        return { "status": "ok",
                 "provenance_id": str( prov.id ) }


# ======================================================================

class TagProvenance( BaseProvenance ):
    def do_the_things( self, tag, process, provid, replace=0 ):
        with db.DBCon() as dbcon:
            self.tag_provenance( dbcon, tag, process, provid, replace )
        return { "status": "ok" }


# ======================================================================

class ProvenancesForTag( BaseProvenance ):
    def do_the_things( self, tag ):
        with db.DBCon() as dbcon:
            rows, cols = dbcon.execute( "SELECT p.* FROM provenance p "
                                        "INNER JOIN provenance_tag t ON p.id=t.provenance_id "
                                        "WHERE t.tag=%(tag)s",
                                        { 'tag': tag } )
            provs = [ { cols[i]: row[i] for i in range( len(cols) ) } for row in rows ]
            for prov in provs:
                self.get_upstreams( prov, dbcon )

        return provs


# ======================================================================

class GetL2Image( BaseView ):
    def do_the_things( self, imageid ):
        with db.DBCon( dictcursor=True ) as dbcon:
            rows = dbcon.execute( "SELECT * FROM l2image WHERE id=%(id)s", { 'id': imageid } )

        if len( rows ) > 1:
            return f"Database corruption: multiple l2image with id {imageid}", 422
        elif len( rows ) == 0:
            return f"L2image not found: {imageid}", 422
        else:
            return rows[0]


# ======================================================================

class FindL2Images( BaseView ):
    def do_the_things( self ):
        equalses = { 'id', 'observation_id', 'sca', 'band', 'filepath', 'format', 'processing_status',
                     'program' }
        minmaxes = { 'ra', 'dec', 'ra_corner_00', 'ra_corner_01', 'ra_corner_10', 'ra_corner_11',
                     'dec_corner_00', 'dec_corner_01', 'dec_corner_10', 'dec_corner_11',
                     'width', 'height', 'mjd', 'exptime', 'position_angle' }
        allowed_keys = { 'provenance', 'provenance_tag', 'process', 'order_by', 'limit', 'offset' }
        allowed_keys = allowed_keys.union( equalses )
        allowed_keys = allowed_keys.union( minmaxes )
        data = self.check_json_keys( set(), allowed_keys, minmax_keys=minmaxes )

        q = sql.SQL( "SELECT * FROM l2image WHERE " )

        with db.DBCon( dictcursor=True ) as dbcon:
            data, provid = self.get_provenance_id( data, dbcon=dbcon )
            conditions = [ sql.SQL( "provenance_id=%(provid)s" ) ]
            subdict = { 'provid': provid }

            ( data,
              conditions,
              subdict,
              finalclause ) = self.make_sql_conditions( data,
                                                        equalses=equalses,
                                                        minmaxes=minmaxes,
                                                        cornerpolypairs=[ ('ra', 'dec') ],
                                                        conditions=conditions,
                                                        subdict=subdict
                                                       )
            if len(data) != 0:
                return f"Error, unknown parameters: {data.keys()}", 422

            q += conditions + finalclause
            return dbcon.execute( q, subdict )


# ======================================================================

class SaveL2Image( BaseView ):
    def do_the_things( self ):
        if not flask.request.is_json:
            return "Expected image info in json POST; didn't get any.", 422

        needed_keys = { 'id', 'provenance_id', 'band', 'ra', 'dec',
                        'ra_corner_00', 'ra_corner_01', 'ra_corner_10', 'ra_corner_11',
                        'dec_corner_00', 'dec_corner_01', 'dec_corner_10', 'dec_corner_11',
                        'filepath', 'format', 'mjd', 'exptime' }
        allowed_keys = needed_keys.union( { 'observation_id', 'sca', 'extension', 'width', 'height',
                                            'properties', 'position_angle', 'processing_status',
                                            'program' } )
        data = self.check_json_keys( needed_keys, allowed_keys )
        keysql, subs = self.build_sql_insert( data.keys() )
        q = sql.SQL( "INSERT INTO l2image(" ) + keysql + sql.SQL( ") VALUES (" ) + sql.SQL( subs ) + sql.SQL( ")" )

        with db.DBCon( dictcursor=True ) as dbcon:
            dbcon.execute( q, data )
            row = dbcon.execute( "SELECT * FROM l2image WHERE id=%(id)s", { 'id': data['id'] } )
            dbcon.commit()

        return row


# ======================================================================

class BulkSaveL2Images( BaseView ):
    def do_the_things( self ):
        if not flask.request.is_json:
            return "Expected image info in json POST; didn't get json.", 422

        needed_keys = { 'id', 'provenance_id', 'band', 'ra', 'dec',
                        'ra_corner_00', 'ra_corner_01', 'ra_corner_10', 'ra_corner_11',
                        'dec_corner_00', 'dec_corner_01', 'dec_corner_10', 'dec_corner_11',
                        'filepath', 'format', 'mjd', 'exptime' }
        allowed_keys = needed_keys.union( { 'observation_id', 'sca', 'extension', 'width', 'height',
                                            'properties', 'position_angle', 'processing_status',
                                            'program' } )
        data = self.check_json_keys( needed_keys, allowed_keys )

        # ?ignore_conflicts=1 skips the images whose id is already in the table instead of
        #   failing the whole batch, so that a caller can send the same images again.
        ignore_conflicts = flask.request.args.get( 'ignore_conflicts', '' ).lower() in ( '1', 'true', 'yes' )

        try:
            if ignore_conflicts:
                # ON CONFLICT (id) DO NOTHING; returns the number of rows that were inserted.
                ninserted = db.L2Image.bulk_insert_or_upsert( data )
                return { "status": "ok", "inserted": ninserted }
            # Passing assume_no_conflict=True here.  That's a poorly named parameter.
            #   What we want is for it to error out if there is a conflict.
            db.L2Image.bulk_insert_or_upsert( data, assume_no_conflict=True )
        except Exception as ex:
            return f"Got an exception trying to bulk insert images: {ex}", 422

        return { "status": "ok" }


# ======================================================================

class SetL2ImageStatus( BaseView ):
    """Move l2images from one processing_status to another.

    Only the listed images that are currently in from_status change, so a caller that is too
    late (the image has already moved on) does not overwrite the newer status.  Returns the
    ids that did change.
    """

    _statuses = ( 'standby', 'ingested', 'queued', 'processing', 'done', 'failed' )

    def do_the_things( self ):
        data = self.check_json_keys( { 'ids', 'from_status', 'to_status' },
                                     { 'ids', 'from_status', 'to_status' } )
        for key in [ 'from_status', 'to_status' ]:
            if data[key] not in self._statuses:
                return f"Unknown {key} {data[key]!r}; must be one of {self._statuses}", 422
        if not isinstance( data['ids'], list ):
            return "ids must be a list of l2image ids", 422
        if len( data['ids'] ) == 0:
            return { 'updated': [] }

        q = ( "UPDATE l2image SET processing_status=%(to_status)s, status_updated_at=NOW(), "
              "  queued_at=CASE WHEN %(to_status)s='queued' THEN NOW() ELSE queued_at END "
              "WHERE id=ANY(%(ids)s::uuid[]) AND processing_status=%(from_status)s "
              "RETURNING id" )
        with db.DBCon( dictcursor=True ) as dbcon:
            rows = dbcon.execute( q, data )
            dbcon.commit()

        return { 'updated': [ str( row['id'] ) for row in rows ] }


# ======================================================================

class SaveSegmentationMap( BaseView ):
    def do_the_things( self ):
        if not flask.request.is_json:
            return "Expected segmap info in json POST; didn't get any.", 422

        needed_keys = { 'id', 'provenance_id', 'band', 'ra', 'dec', 'filepath', 'format' }
        for which in [ 'ra', 'dec' ]:
            for corner in [ '00', '01', '10', '11' ]:
                needed_keys.add( f"{which}_corner_{corner}" )
        allowed_keys = { 'width', 'height', 'l2image_id' }.union( needed_keys )
        data = self.check_json_keys( needed_keys, allowed_keys )

        keysql, subs = self.build_sql_insert( data.keys() )
        q = sql.SQL( "INSERT INTO segmap(" ) + keysql + sql.SQL( ") VALUES (" ) + sql.SQL( subs ) + sql.SQL( ")" )

        with db.DBCon( dictcursor=True ) as dbcon:
            dbcon.execute( q, data )
            row = dbcon.execute( "SELECT * FROM segmap WHERE id=%(id)s", {'id': data['id']} )
            dbcon.commit()

        return row


# ======================================================================

class GetSegmentationMap( BaseView ):
    def do_the_things( self, segmapid ):
        with db.DBCon( dictcursor=True ) as dbcon:
            rows = dbcon.execute( "SELECT * FROM segmap WHERE id=%(id)s", {'id': segmapid} )

        if len(rows) == 0:
            return f"Segmentation map {segmapid} not found.", 422
        elif len(rows) > 1:
            return f"Database corruption, multiple segmaps with id {segmapid}.  This should never happen.", 422
        else:
            return rows[0]


# ======================================================================

class FindSegmentationMap( BaseView ):
    def do_the_things( self ):
        equalses = { 'id', 'band', 'filepath', 'format', 'l2image_id' }
        minmaxes = { 'ra', 'dec', 'ra_corner_00', 'ra_corner_01', 'ra_corner_10', 'ra_corner_11',
                     'dec_corner_00', 'dec_corner_01', 'dec_corner_10', 'dec_corner_11', 'width', 'height' }
        allowed_keys = { 'provenance', 'provenance_tag', 'process', 'order_by', 'limit', 'offset' }
        allowed_keys = allowed_keys.union( equalses )
        allowed_keys = allowed_keys.union( minmaxes )
        data = self.check_json_keys( set(), allowed_keys, minmax_keys=minmaxes )

        q = sql.SQL( "SELECT * FROM segmap WHERE " )

        with db.DBCon( dictcursor=True ) as dbcon:
            data, provid = self.get_provenance_id( data, dbcon=dbcon )
            conditions = [ sql.SQL( "provenance_id=%(provid)s" ) ]
            subdict = { 'provid': provid }

            ( data,
              conditions,
              subdict,
              finalclause ) = self.make_sql_conditions( data,
                                                        equalses=equalses,
                                                        minmaxes=minmaxes,
                                                        cornerpolypairs=[ ('ra', 'dec') ],
                                                        conditions=conditions,
                                                        subdict=subdict
                                                       )
            if len(data) != 0:
                return f"Error, unknown parameters: {data.keys()}", 422

            q += conditions + finalclause
            return dbcon.execute( q, subdict )


# ======================================================================

class GetDiaObject( BaseView ):
    """Get a diaobject

    Call api endpoint /getdiaobject/<object_id>

    Returns
    -------
       Either a 422 if there's a problem, a 500 if something went
       horribly wrong, or a 400 with a json dictionary with keys:

          id: str of uuid
          provenance_id: str of uuid
          name: str or None
          iauname: str or None
          ra: float
          dec: float
          mjd_discovery: float
          mjd_peak: float or None
          mjd_start: float or None
          mjd_end: float or None
          properties: dict or None
          ndetected: DEPRECATED, PLEASE IGNORE

    """

    def do_the_things( self, diaobjectid ):
        with db.DBCon( dictcursor=True ) as dbcon:
            rows = dbcon.execute( "SELECT * FROM diaobject WHERE id=%(id)s", { 'id': diaobjectid } )

        if len(rows) > 1:
            return f"Database corruption; multiple diaobjects with id {diaobjectid}", 422
        elif len(rows) == 0:
            return f"Object not found: {diaobjectid}", 422
        else:
            return rows[0]


# ======================================================================

class FindDiaObjects( BaseView ):
    def do_the_things( self, provid=None ):
        equalses = { 'id', 'name', 'iauname' }
        minmaxes = { 'ra', 'dec', 'ndetected', 'mjd_discovery', 'mjd_peak', 'mjd_start', 'mjd_end' }
        allowed_keys = { 'provenance', 'provenance_tag', 'process', 'radius', 'order_by', 'limit', 'offset' }
        allowed_keys = allowed_keys.union( equalses )
        allowed_keys = allowed_keys.union( minmaxes )
        data = self.check_json_keys( set(), allowed_keys, minmax_keys=minmaxes )

        q = sql.SQL( "SELECT * FROM diaobject WHERE " )

        with db.DBCon( dictcursor=True ) as dbcon:
            if provid is not None:
                if any( i in data for i in [ 'provenance', 'provenance_tag', 'process' ] ):
                    return ( "Error, cannot pass provenance information in POST data when passing a "
                             "provenance id in the URL." )
            else:
                data, provid = self.get_provenance_id( data, dbcon=dbcon )

            conditions = [ sql.SQL( "provenance_id=%(provid)s" ) ]
            subdict = { 'provid': provid }

            ( data,
              conditions,
              subdict,
              finalclause ) = self.make_sql_conditions( data,
                                                        equalses=equalses,
                                                        minmaxes=minmaxes,
                                                        q3ctriplets=[ ('ra', 'dec', 'radius') ],
                                                        conditions=conditions,
                                                        subdict=subdict
                                                       )
            if len(data) != 0:
                return f"Error, unknown parameters: {list(data.keys())}", 422

            q += conditions + finalclause
            return dbcon.execute( q, subdict )


# ======================================================================

class DiaObjectMixin:
    def check_and_save_diaobject_if_needed( self, data, dbcon=None ):
        needed_keys = { 'provenance_id', 'ra', 'dec', 'mjd_discovery' }
        allowed_keys = { 'id', 'iauname', 'name', 'mjd_peak', 'mjd_start',
                         'mjd_end', 'properties', 'association_radius', 'duplicate_ok' }.union( needed_keys )
        data = self.check_json_keys( needed_keys, allowed_keys, request_json=data )

        passed_keys = set( data.keys() )
        if not passed_keys.issubset( allowed_keys ):
            raise RuntimeError( f"Unknown keys: {passed_keys - allowed_keys}" )
        if not needed_keys.issubset( passed_keys ):
            raise RuntimeError( f"Missing required keys: {needed_keys - passed_keys}" )
        if any( data[i] is None for i in needed_keys ):
            raise RuntimeError( f"None of the necessary keys can be None: {needed_keys}" )

        if 'id' not in data:
            data['id'] = uuid.uuid4()

        association_radius = None
        if 'association_radius' in data:
            association_radius = data['association_radius']
            del data['association_radius']
        else:
            association_radius = 1.0

        duplicate_ok = False
        if 'dupliate_ok' in data:
            duplicate_ok = data['duplicate_ok']
            del data['duplicate_ok']

        with db.DBCon( dbcon, dictcursor=True ) as dbcon:
            try:
                rows = dbcon.execute( "SELECT * FROM diaobject WHERE id=%(id)s", { 'id': data['id'] } )
                if len(rows) != 0:
                    raise RuntimeError( f"diaobject id {data['id']} already exists!" )

                dbcon.execute( "LOCK TABLE diaobject" )

                # Check to see if there's an existing object (oldobj) within
                #   association_radius of this new object.  If so,
                #   dont' make a new object, just return the old object.
                oldobj = None
                rows = dbcon.execute( "SELECT * FROM ("
                                      "  SELECT o.*,q3c_dist(%(ra)s,%(dec)s,o.ra,o.dec) AS dist "
                                      "  FROM diaobject o "
                                      "  WHERE o.provenance_id=%(prov)s "
                                      "  AND q3c_radial_query(o.ra,o.dec,%(ra)s,%(dec)s,%(rad)s) "
                                      ") subq "
                                      "ORDER BY dist LIMIT 1",
                                      { 'prov': data['provenance_id'], 'ra': data['ra'], 'dec': data['dec'],
                                        'rad': association_radius / 3600. } )
                if len(rows) > 0:
                    oldobj = rows[0]
                    del oldobj['dist']

                if ( oldobj is None ) and ( 'name' in data ) and ( not duplicate_ok ):
                    rows = dbcon.execute( "SELECT * FROM diaobject WHERE name=%(name)s AND provenance_id=%(prov)s",
                                          { 'name': data['name'], 'prov': data['provenance_id'] } )
                    if len(rows) > 0:
                        raise RuntimeError( f"diaobject with name {data['name']} in provenance "
                                            f"{data['provenance_id']} already exists!", 422 )

                if oldobj is not None:
                    # TODO : with the introduction of the diasource table, we should
                    #   be able to just remove the ndetected column from diaobject.
                    #   That should be done in the diasource PR?
                    #
                    # (Previous comment:
                    #   TODO THIS IS TERRIBLE RIGHT NOW!
                    #   We need more database structure to do this right.  We want
                    #     to make sure that this isn't a detection from the same image
                    #      that was one of the previous detections.  For now, though,
                    #     just do this as the simplest stupid thing to do.
                    # )
                    oldobj['ndetected'] += 1
                    dbcon.execute( "UPDATE diaobject SET ndetected=%(ndet)s WHERE id=%(id)s",
                                   { 'id': oldobj['id'], 'ndet': oldobj['ndetected'] } )
                    dbcon.commit()
                    return oldobj

                else:
                    q = sql.SQL( "INSERT INTO diaobject({names}) VALUES({values})"
                                ).format( names=sql.SQL(",").join( sql.Identifier(k) for k in data.keys() ),
                                          values=sql.SQL(",").join( [ sql.Literal(Jsonb(v)) if isinstance(v, dict)
                                                                      else v for v in data.values() ] ) )
                    SNLogger.info( f"About to send query {q.as_string()}" )
                    dbcon.execute( q )
                    rows = dbcon.execute( sql.SQL( "SELECT * FROM diaobject WHERE id={i}" ).format( i=data['id'] ) )
                    if len(rows) == 0:
                        raise RuntimeError( f"Error, saved diaobject {data['id']}, but it's not "
                                            f"showing up in the database" )
                    elif len(rows) > 1:
                        raise RuntimeError( f"Database corruption, more than one diaobject with id={data['id']}; "
                                            f"this should never happen." )
                    else:
                        dbcon.commit()
                        return rows[0]
            finally:
                # Really make sure to relelase the lock
                dbcon.rollback()


class SaveDiaObject( BaseView, DiaObjectMixin ):
    """Create a new diaobject.

    Call api endpoint /savediaobject

    POST data must be a json dictionary wity keys:
      id: str of UUID; optional
         ID of the diaobject to save.  Usually you don't want to pass
         this, just let the server generate one, but if you do generate
         one do it right.  (No 00000000-0000-0000-0000-000000000001 or
         any shenanigans like that.)

      provenance_id: str of UUID; required
         id of the provenance of this diaobject.  Must exist.

      ra: float; required
         RA of the object.  (TODO: document diaobject_position etc.)

      dec: float; requred.
         Dec of the object.

      association_radius: float; optional.
         Existing objects within this many arcseconds of (ra, dec) will
         be considered to be the same object as this one.  (Practically
         speaking: if you try to save an object, the closest existing
         object, if there is one within this radius, will be treated as
         this object already in the database.)

         Defaults to 1.0; probably you should use that database to avoid
         inconsistent deduplication.

      mjd_discovery: float; required
         MJD of the image where this object was first detected.

      iauname: str; optional
         TNS / IAU name for this object

      name: str; optional
         Some other name for this object.

      mjd_peak: float; optional.
         Peak of the object's lightcurve, if known.  This was used with
         simulated lightcurves in tests; it's not clear that this should
         ever be used in production, because the detailed value will
         depend on the lightcurve fit.

      mjd_start: float, optional.
         The earliest time when this diaobject is emitting light.  This
         was used in simulations; it's not clear that we should use it
         in production because we usually won't know, and because the
         "write once" nature of database tables like diaobject mean that
         we don't want to be updating this willy-nilly.  (If we *did*
         want to update it, we should instead have a *separate* table
         "object_timing" or some such that has its *own* provenance, so
         update = new provenance.)

      mjd_end: float, optional.
         The latest time when this diaobject is emitting light.  All the
         same caveats apply as to mjd_start.

      properties: dict, optional.
         Any additional stuff you want to save with the diaobject.

    Returns
    -------
       Either a 422 if there's a problem, a 500 if something went
       horribly wrong, or a 400 with a json dictionary with keys:

          id: str of uuid
          provenance_id: str of uuid
          name: str or None
          iauname: str or None
          ra: float
          dec: float
          mjd_discovery: float
          mjd_peak: float or None
          mjd_start: float or None
          mjd_end: float or None
          properties: dict or None
          ndetected: DEPRECATED, PLEASE IGNORE

    """


    def do_the_things( self ):
        if flask.request.is_json:
            return self.check_and_save_diaobject_if_needed( flask.request.json )
        else:
            return "Expected diaobject data in json POST data, didn't get any.", 422


# ======================================================================

class GetDiaObjectPosition( BaseView ):
    def do_the_things( self, provid, diaobjectid=None ):
        with db.DBCon( dictcursor=True ) as dbcon:
            if diaobjectid is not None:
                rows = dbcon.execute( "SELECT * FROM diaobject_position "
                                      "WHERE provenance_id=%(provid)s AND diaobject_id=%(objid)s",
                                      { 'provid': provid, 'objid': diaobjectid } )
                if len(rows) == 0:
                    return "No postion for diaobject {diaobjectid} in with position provenance {provid}", 422
                return rows[0]

            if not flask.request.is_json:
                return "getdiaobjectposition/<provid> requires JSON POST data", 422
            data = flask.request.json
            if 'diaobject_ids' not in data:
                return "getdiaobjectposition/<provid> requres diaobject_ids in POST JSON dict", 422

            rows = dbcon.execute( "SELECT * FROM diaobject_position "
                                  "WHERE provenance_id=%(provid)s AND diaobject_id=ANY(%(objids)s)",
                                  { 'provid': provid, 'objids': data['diaobject_ids'] } )
            return rows


# ======================================================================

class SaveDiaObjectPosition( BaseView ):
    def do_the_things( self ):
        if not flask.request.is_json:
            return "Expected diaobject position data in json POST data, didn't get any.", 422

        data = flask.request.json
        needed_keys = { 'provenance_id', 'diaobject_id', 'ra', 'dec' }
        allowed_keys = { 'id', 'ra_err', 'dec_err', 'ra_dec_covar' }.union( needed_keys )
        passed_keys = set( data.keys() )
        if not passed_keys.issubset( allowed_keys ):
            return f"Unknown keys: {passed_keys - allowed_keys}", 422
        if not needed_keys.issubset( passed_keys ):
            return f"Missing required keys: {passed_keys - needed_keys}", 422
        if any( data[i] is None for i in needed_keys ):
            return f"None of the necessary keys can be None: {needed_keys}"

        if ( 'id' not in data ) or ( data['id'] is None ):
            data['id'] = uuid.uuid4()

        with db.DBCon( dictcursor=True ) as dbcon:
            rows = dbcon.execute( "SELECT * FROM provenance WHERE id=%(id)s", { 'id': data['provenance_id'] } )
            if len(rows) == 0:
                return f"Unknown provenance {data['provenance_id']}", 422

            dbcon.execute( "LOCK TABLE diaobject_position" )

            rows = dbcon.execute( "SELECT * FROM diaobject_position "
                                  "WHERE diaobject_id=%(objid)s AND provenance_id=%(provid)s",
                                  { 'objid': data['diaobject_id'], 'provid': data['provenance_id'] } )
            if len(rows) != 0:
                return ( f"Object {data['diaobject_id']} already has a position "
                         f"with provenance {data['provenance_id']}" ), 422

            pos = db.DiaObjectPosition( dbcon=dbcon, **data )
            # This insert will commit, which will end the transaction
            pos.insert( dbcon=dbcon )

            return pos.to_dict( dbcon=dbcon )


# ======================================================================

class DiaSourceMixin:
    float_keys = [
        'template_local_bkg', 'template_local_bkg_std', 'template_square_1_flux', 'template_square_1_flux_err',
        'template_square_1_snr', 'template_square_3_flux', 'template_square_3_flux_err', 'template_square_3_snr',
        'template_square_5_flux', 'template_square_5_flux_err', 'template_square_5_snr',
        'template_square_1_over_3', 'template_square_3_over_5', 'template_square_peak_3_flux',
        'template_square_peak_3_over_3', 'template_moment_t', 'template_moment_e', 'template_aper_r2_flux',
        'template_aper_r2_flux_err', 'template_aper_r2_snr', 'template_aper_r2_npix_valid',
        'template_aper_r3_flux', 'template_aper_r3_flux_err', 'template_aper_r3_snr',
        'template_aper_r3_npix_valid', 'template_aper_r5_flux', 'template_aper_r5_flux_err',
        'template_aper_r5_snr', 'template_aper_r5_npix_valid', 'template_peak', 'template_peak_snr',
        'science_local_bkg', 'science_local_bkg_std', 'science_square_1_flux', 'science_square_1_flux_err',
        'science_square_1_snr', 'science_square_3_flux', 'science_square_3_flux_err', 'science_square_3_snr',
        'science_square_5_flux', 'science_square_5_flux_err', 'science_square_5_snr', 'science_square_1_over_3',
        'science_square_3_over_5', 'science_square_peak_3_flux', 'science_square_peak_3_over_3',
        'science_moment_t', 'science_moment_e', 'science_aper_r2_flux', 'science_aper_r2_flux_err',
        'science_aper_r2_snr', 'science_aper_r2_npix_valid', 'science_aper_r3_flux', 'science_aper_r3_flux_err',
        'science_aper_r3_snr', 'science_aper_r3_npix_valid', 'science_aper_r5_flux', 'science_aper_r5_flux_err',
        'science_aper_r5_snr', 'science_aper_r5_npix_valid', 'science_peak', 'science_peak_snr'
    ]

    int_keys = [
        'template_npix_nonfinite_in_aperture', 'template_flags_center', 'template_flags_or',
        'template_flags_npix_any', 'template_flags_npix_bad', 'template_flags_npix',
        'science_npix_nonfinite_in_aperture', 'science_flags_center', 'science_flags_or', 'science_flags_npix_any',
        'science_flags_npix_bad', 'science_flags_npix'
    ]

    bool_keys = [ 'science_in_bounds' ]

    float_keys_set = set( float_keys )
    int_keys_set = set( int_keys )
    bool_keys_set = set( bool_keys )

    def check_and_insert_diasource_if_needed( self, data, dbcon=None ):
        needed_keys = { 'provenance_id', 'diaobject_id', 'image_id', 'template_id', 'science_x', 'science_y' }
        optional_keys = { 'id', 'exist_ok', 'verify', 'atol', 'rtol' }
        allowed_keys = needed_keys.union( optional_keys )
        allowed_keys = allowed_keys.union( self.float_keys_set )
        allowed_keys = allowed_keys.union( self.int_keys_set )
        allowed_keys = allowed_keys.union( self.bool_keys_set )

        data = self.check_json_keys( needed_keys, allowed_keys, request_json=data )

        exist_ok = bool( data['exist_ok'] ) if 'exist_ok' in data else False
        verify = bool( data['verify'] ) if 'verify' in data else True
        xytol = float( data['xytol'] ) if 'xytol' in data and data['xytol'] is not None else 0.1
        atol = float( data['atol'] ) if 'atol' in data and data['atol'] is not None else None
        rtol = ( data['rtol'] ) if 'rtol' in data else 1e-6
        rtol = float( rtol ) if rtol is not None else None

        # RACE CONDITION WARNING.  Right now we don't lock the diasource table.  That's probably
        #    a bad idea from a performance point of view.  As such, it's *possible* the same
        #    source will get saved more than once if more than one process happens to be subtracting
        #    the same image and template at the same time.  (Ideally that shouldn't happen, of course.)

        with db.DBCon( dbcon, dictcursor=True ) as dbcon:
            rows = dbcon.execute( sql.SQL( textwrap.dedent(
                """\
                SELECT * FROM diasource
                WHERE provenance_id={provid}
                  AND diaobject_id={objid}
                  AND image_id={imgid}
                  AND template_id={templid}
                  AND science_x>={minx} AND science_x<={maxx}
                  AND science_y>={miny} AND science_y<={maxy}
                """
            ) ).format( provid=data['provenance_id'],
                        objid=data['diaobject_id'],
                        imgid=data['image_id'],
                        templid=data['template_id'],
                        minx=data['science_x'] - xytol,
                        maxx=data['science_x'] + xytol,
                        miny=data['science_y'] - xytol,
                        maxy=data['science_y'] + xytol
                       ) )
            if len(rows) > 1:
                raise RuntimeError( "Database corruption, forced photometry point already multiply defined!" )

            elif len(rows) == 1:
                if not exist_ok:
                    raise RuntimeError( "Error, diasource already exists." )
                row = rows[0]

                if verify:
                    # Using pandas not numpy because it has nullable types
                    rowfloats = pandas.array( [ row[k] for k in self.float_keys ], dtype='Float32' )
                    rowfloatna = pandas.isna( rowfloats )
                    rowfloats = rowfloats[ ~rowfloatna ]
                    datafloats = pandas.array( [ pandas.NA if k not in data else data[k] for k in self.float_keys ],
                                               dtype='Float32' )
                    datafloatna = pandas.isna( datafloats )
                    datafloats = datafloats[ ~datafloatna ]

                    rowints = pandas.array( [ row[k] for k in self.int_keys ], dtype='Int32' )
                    rowintna = pandas.isna( rowints )
                    rowints = rowints[ ~rowintna ]
                    dataints = pandas.array( [ pandas.NA if k not in data else data[k] for k in self.int_keys ],
                                             dtype='Int32' )
                    dataintna = pandas.isna( dataints )
                    dataints = dataints[ ~dataintna ]

                    rowbools = pandas.array( [ row[k] for k in self.bool_keys ], dtype='boolean' )
                    databools = pandas.array( [ False if k not in data else data[k] for k in self.bool_keys ],
                                              dtype='boolean' )

                    ok = ( all( rowbools == databools )
                           and
                           all( rowintna == dataintna )
                           and
                           all( rowints == dataints )
                           and
                           all( rowfloatna == datafloatna )
                           and
                           ( ( atol is None ) or all( np.fabs( rowfloats - datafloats ) <= atol ) )
                           and
                           ( ( rtol is None ) or all ( np.fabs( (rowfloats - datafloats) / rowfloats ) <= rtol ) )
                          )

                    if not ok:
                        raise RuntimeError( "Error, an inconsistent diasource already exists." )

                # Just return the consistent existing point
                return row

            else:
                diasource = { k: v for k, v in data.items() if k not in optional_keys }
                if 'id' in diasource:
                    diasource['id'] = asUUID( diasource['id'] )
                else:
                    diasource['id'] = uuid.uuid4()
                fields = sql.SQL(",").join( sql.Identifier(k) for k in diasource.keys() )
                values = sql.SQL(",").join( v for v in diasource.values() )
                dbcon.execute_nofetch( sql.SQL( "INSERT INTO diasource({fields}) VALUES ({values})" )
                                       .format( fields=fields, values=values ) )
                rows = dbcon.execute( sql.SQL( "SELECT * FROM diasource WHERE id={i}" ).format( i=diasource['id'] ) )
                if len(rows) == 0:
                    return "Failed to find diasource in database after inserting it!", 422
                elif len(rows) > 1:
                    return ( f"Diasource id {diasource['id']} in database multiple times; this should never happen",
                             422 )
                else:
                    diasource = rows[0]
                dbcon.commit()

                return diasource


class SaveDiaSource( BaseView, DiaSourceMixin ):
    """Create a single new diasource.

    Call api endpoint /savediasource

    POST data must be a json dictionary with keys:
       id: str of UUID
         (optional) the uuid of the diaforcedsource.  If one is not
         given, a new one will be generated.

       provenance_id: str of UUID
         provenance id for diaforcedsource

       diaobject_id: str of UUID
         the object this is a measurement of

       image_id: str of UUID
         the science image

       template_id: str of UUID
         the template image.  diaforcedphot implicitly assumes a one
         science minus one template subtraction.  If we want to subtract
         a coadded template, then that coadded template should be in the
         database and this should be its id

       science_x: real
         x pixel position of the source on the image identified by image_id

       science_y: real
         y pixel position of the source on the image identified by image_id

       exist_ok: bool (optional)
         If 1 (or something that's true), we're ok if the point already
         exists.  By default, it's an error to try to save the same
         point more than once.

         A point will be identified as the same as an existing point if
         provenance_id, image_id, and template_id are all the same, and
         science_x and science_y are the same within xytol.

       verify: bool (optional), default True
         Ignored if exist_ok is False.  If exit_ok is True, and verify
         is True, then if an existing diasource matches the
         newdiasource, an error will be raised if all the int and bool
         columns aren't the same, and if all the float columns don't
         match within atol and rtol (below).

       xytol: real, default 0.1
         The tolerance in pixel position for a source to be considered the same as an exsiting source.

       atol: real or None, default None (optional)
         If not None, and exist_ok is true, then float columns must be within this
         of an existing poitn (if there is one) to avoid an error.

       rtol: real or None, default 1e-6 (optional)
         If not None, and exist_ok is true, then float columns must be
         within this fraction of what exists to avoid an error.
         Remember that fluxes near 0 can easily violate this without
         being meaningful!)

       additional float64 columns:
         template_local_bkg, template_local_bkg_std, template_square_1_flux, template_square_1_flux_err,
         template_square_1_snr, template_square_3_flux, template_square_3_flux_err, template_square_3_snr,
         template_square_5_flux, template_square_5_flux_err, template_square_5_snr, template_square_1_over_3,
         template_square_3_over_5, template_square_peak_3_flux, template_square_peak_3_over_3,
         template_moment_t, template_moment_e, template_aper_r2_flux, template_aper_r2_flux_err,
         template_aper_r2_snr, template_aper_r2_npix_valid, template_aper_r3_flux, template_aper_r3_flux_err,
         template_aper_r3_snr, template_aper_r3_npix_valid, template_aper_r5_flux, template_aper_r5_flux_err,
         template_aper_r5_snr, template_aper_r5_npix_valid, template_peak, template_peak_snr,
         science_local_bkg, science_local_bkg_std, science_square_1_flux, science_square_1_flux_err,
         science_square_1_snr, science_square_3_flux, science_square_3_flux_err, science_square_3_snr,
         science_square_5_flux, science_square_5_flux_err, science_square_5_snr, science_square_1_over_3,
         science_square_3_over_5, science_square_peak_3_flux, science_square_peak_3_over_3, science_moment_t,
         science_moment_e, science_aper_r2_flux, science_aper_r2_flux_err, science_aper_r2_snr,
         science_aper_r2_npix_valid, science_aper_r3_flux, science_aper_r3_flux_err, science_aper_r3_snr,
         science_aper_r3_npix_valid, science_aper_r5_flux, science_aper_r5_flux_err, science_aper_r5_snr,
         science_aper_r5_npix_valid, science_peak, science_peak_snr

       additional int64 columns:
         template_npix_nonfinite_in_aperture, template_flags_center, template_flags_or,
         template_flags_npix_any, template_flags_npix_bad, template_flags_npix,
         science_npix_nonfinite_in_aperture, science_flags_center, science_flags_or, science_flags_npix_any,
         science_flags_npix_bad, science_flags_npix

       additional bool columns:
          science_in_bounds

    Returns
    -------
      Either a 422 if there's a problem, a 500 if something went
      horribly wrong, or a 400 with a json dictionary with keys:
       id
       provenance_id
       diaobject_id
       image_id
       template_id
       science_x
       science_y
       [ plus all float, int, and bool columns listed above ]

    """

    def do_the_things( self ):
        if flask.request.is_json:
            return self.check_and_insert_diasource_if_needed( flask.request.json )
        else:
            return "Expected diasource info in json POST data, didn't get any.", 422


# ======================================================================

class GetDiaSource( BaseView ):
    """Get a diasource.

    Call api endpoint /getdiasource/<diasource_id>

    Returns a dictionary with keys:
      id
      provenance_id
      diaobject_id
      image_id
      template_id
      science_x
      science_y
      ...and a whole bunch of other keys you can find in the docstring for SaveDiaSource.

    """

    def do_the_things( self, sourceid ):
        with db.DBCon( dictcursor=True ) as dbcon:
            rows = dbcon.execute( sql.SQL( "SELECT * FROM diasource WHERE id={i}" ).format( i=sourceid ) )
            if len(rows) == 0:
                return f"Unknown diasource {sourceid}", 422
            elif len(rows) > 1:
                return f"Multiple diasources with id {sourceid}; this should never happen.", 422
            else:
                return rows[0]


# ======================================================================

class GetDiaSourcesForDiaObject( BaseView ):
    """Get all diasources for a given diaobject.

    Call one of the two following api endpoints:

       /getdiasourcesfordiaobject/<provid>/<diaobjectid>

    or

      /getdiasourcesfordiaobject/<provtag>/<process>/</diaobjectid>

    You will get back a json dictionary with a *whole bunch* of keys.
    This includes all the keys described in the SaveDiaSource docstring,
    *plus* mjd and band (pulled from the images table).

    The value of each dictionary is a list. The lists should all have
    the same length.

    This dictionary should be suitable for direct import into a pandas
    DataFrame, BUT WARNING: don't just do that, make sure you're using
    PyArrow types that have nullable integers.  Otherwise, your integers
    will be converted into floats and you will become sad.

    """

    def do_the_things( self, provtag, process, diaobjectid=None ):
        with db.DBCon() as dbcon:
            if diaobjectid is None:
                provid = provtag
                diaobjectid = process
            else:
                provid = self.get_provenance_id_from_provtag( provtag, process, dbcon=dbcon )

            rows, cols = dbcon.execute( sql.SQL( textwrap.dedent(
                """\
                SELECT i.mjd, i.band, s.*
                FROM diasource s
                INNER JOIN l2image i ON s.image_id=i.id
                WHERE s.diaobject_id={diaobjid}
                  AND s.provenance_id={provid}
                ORDER BY i.mjd, i.band
                """
            ) ).format( diaobjid=diaobjectid, provid=provid ) )

            return { cols[i]: [ row[i] for row in rows ] for i in range( len(cols) ) }


# ======================================================================

class SaveDiaForcedSource( BaseView ):
    """Create a new diaforcedsource.

    Call api endpoint /savediaforcedsource

    POST data must be a json dictionary with keys:
       id: str of UUID
         (optional) the uuid of the diaforcedsource.  If one is not
         given, a new one will be generated.

       provenance_id: str of UUID
         provenance id for diaforcedsource

       diaobject_id: str of UUID
         the object this is a measurement of

       diaobject_position_id: str of UUID  (optional)
         the position of the object used for the measurement.
         If this is null, it means the ra/dec from the diaobject
         table was used.

       image_id: str of UUID
         the science image

       template_id: str of UUID
         the template image.  diaforcedphot implicitly assumes a one
         science minus one template subtraction.  If we want to subtract
         a coadded template, then that coadded template should be in the
         database and this should be its id

       flux: float
         flux in nJy

       dflux: float
         uncertainty on flux

       exist_ok: bool (optional)
         If 1 (or something that's true), we're ok if the point already
         exists.  By default, it's an error to try to save the same
         point more than once.

       atol: real or None, default None (optional)
         If not None, and exist_ok is true, then flux and dflux must be
         within this of an existing point (if there is one) to avoid an
         error.

       rtol: real or None, default 1e-6 (optional)
         If not None, and exist_ok is true, then flux and dflux must be
         within this fraction of what exists to avoid an error.
         Remember that fluxes near 0 can easily violate this without
         being meaningful!)

    If id is not given, a new one will be generated.

    Returns
    -------
      Either a 422 if there's a problem, a 500 if something went
      horribly wrong, or a 400 with a json dictionary with keys:
       id
       provenance_id
       diaobject_id
       diaobject_position_id
       image_id
       template_id
       flux
       dflux

    """

    def do_the_things( self ):
        if not flask.request.is_json:
            return "Expected diaforcedsource info in json POST data, didtn't get any.", 422

        needed_keys = { 'provenance_id', 'diaobject_id', 'image_id', 'template_id', 'flux', 'dflux' }
        allowed_keys = needed_keys.union( { 'id', 'diaobject_position_id', 'exist_ok', 'atol', 'rtol' } )
        data = self.check_json_keys( needed_keys, allowed_keys )
        exist_ok = bool( data['exist_ok'] ) if 'exist_ok' in data else False
        atol = float( data['atol'] ) if 'atol' in data and data['atol'] is not None else None
        rtol = ( data['rtol'] ) if 'rtol' in data else 1e-6
        rtol = float( rtol ) if rtol is not None else None
        flux = float( data['flux'] )
        dflux = float( data['dflux'] )

        # RACE CONDITION WARNING.  Right now we don't lock the diaforcedphot table.  It's possible
        #    that somebody will insert a consistent point in between when we check if it's there
        #    and when we insert it ourselves.  If that happens, then it will violate the unique
        #    constraint in the database and there will be an error return.  Better behavior
        #    would be to lock the table (scary) so we don't have to return an error.  Hopefully
        #    this will not happen often enough to be a problem.

        with db.DBCon( dictcursor=True ) as dbcon:
            posclause = ( sql.SQL( "diaobject_position_id={posid}" ).format( posid=data['diaobject_position_id' ] )
                          if 'diaobject_position_id' in data and data['diaobject_position_id'] is not None
                          else sql.SQL( "diaobject_position_id IS NULL" ) )
            rows = dbcon.execute( sql.SQL( textwrap.dedent(
                """\
                SELECT * FROM diaforcedsource
                WHERE provenance_id={provid}
                  AND diaobject_id={objid}
                  AND {posclause}
                  AND image_id={imgid}
                  AND template_id={templid}
                """
            ) ).format( provid=data['provenance_id'],
                        objid=data['diaobject_id'],
                        posclause=posclause,
                        imgid=data['image_id'],
                        templid=data['template_id'] ) )
            if len(rows) > 1:
                return "Database corruption, forced photometry point multiply defined!", 422

            elif len(rows) == 1:
                if not exist_ok:
                    return "Error, diaforcedsource already exists.", 422
                row = rows[0]
                if atol is None:
                    flux_atol_ok = True
                    dflux_atol_ok = True
                else:
                    flux_atol_ok = np.fabs( row['flux'] - flux ) <= atol
                    dflux_atol_ok = np.fabs( row['dflux'] - dflux ) <= atol
                if rtol is None:
                    flux_rtol_ok = True
                    dflux_rtol_ok = True
                else:
                    flux_rtol_ok = np.fabs( row['flux'] - flux ) <= rtol * np.fabs( row['flux'] )
                    dflux_rtol_ok = np.fabs( row['dflux'] - dflux ) <= rtol * np.fabs( row['dflux'] )

                if not all( [ flux_atol_ok, dflux_atol_ok, flux_rtol_ok, dflux_rtol_ok ] ):
                    strio = io.StringIO()
                    atolprint = "None" if atol is None else f"{atol:.3g}"
                    rtolprint = "None" if rtol is None else f"{rtol:.3g}"
                    strio.write( f"Error, a photometry point already exists with flux/dflux within tolerances;\n"
                                 f"    passed flux={flux:.6g} ± {dflux:.6g}, "
                                 f"    existing {row['flux']:.6g} ± {row['dflux']:.6g}\n"
                                 f"    atol = {atolprint}, rtol = {rtolprint}\n"
                                 f"  Violates:"
                                )
                    comma = ""
                    for cond, text in zip( [ flux_atol_ok, dflux_atol_ok, flux_rtol_ok, dflux_rtol_ok ],
                                           [ 'flux atol', 'dflux atol', 'flux rtol', 'dflux rtol' ] ):
                        if not cond:
                            strio.write( f"{comma} {text}" )
                            comma = ","
                    return strio.getvalue(), 422

                # Just return the consistent existing point
                return rows[0]

            else:
                dfp = { 'id': asUUID( data['id'] ) if 'id' in data and data['id'] is not None else uuid.uuid4(),
                        'provenance_id': asUUID( data['provenance_id'] ),
                        'diaobject_id': asUUID( data['diaobject_id'] ),
                        'diaobject_position_id': ( asUUID( data['diaobject_position_id'] )
                                                   if ( ( 'diaobject_position_id' in data ) and
                                                        ( data['diaobject_position_id'] is not None ) )
                                                   else None ),
                        'image_id': asUUID( data['image_id'] ),
                        'template_id': asUUID( data['template_id'] ),
                        'flux': flux,
                        'dflux': dflux
                       }
                fields = sql.SQL(",").join( sql.Identifier(k) for k in dfp.keys() )
                values = sql.SQL(",").join( v for v in dfp.values() )
                dbcon.execute_nofetch( sql.SQL( "INSERT INTO diaforcedsource({fields}) VALUES ({values})" )
                                       .format( fields=fields, values=values ) )
                dbcon.commit()

                return dfp


# ======================================================================

class GetDiaForcedSource( BaseView ):
    """Get a diaforcedsource.

    Call api endpoint /getdiaforcedsource/<diaforcedsource_id>

    Returns a dictionary with keys:
      id
      provenance_id
      diaobject_id
      diaobject_position_id   (may be null)
      image_id
      template_id
      flux
      dflux
    """

    def do_the_things( self, sourceid ):
        with db.DBCon( dictcursor=True ) as dbcon:
            rows = dbcon.execute( sql.SQL( "SELECT * FROM diaforcedsource WHERE id={dpid}" ).format( dpid=sourceid ) )
            if len(rows) == 0:
                return f"Unknown diaforcedsource {sourceid}", 422
            elif len(rows) > 1:
                return f"Multiple diaforcedsources with id {sourceid}; this should never happen.", 422
            else:
                return rows[0]


# ======================================================================
class GetDiaForcedSourceLtcv( BaseView ):
    """Get a sequence of forced photometry.

    Call either with
       /getdiaforcedsourceltcv/<provid>/<diaobjectid>

    or
       /getdiaforcedsourceltcv/<provtag>/<process>/<diaobjectid>

    Optionally, you may include a json-encoded dictionary in POST data with keys:

    include_ids: bool
      Return lightcurve will include id, diaobject_position_id, image_id
      and template_id.  Note that if you don't ask for this, you may get
      back multiple points from the same mjd without any way of
      distinguishing them.  (The difference would be different template
      ids.)

    WARNING: if you don't give include_ids, you will have no way of
    knowing if all the forced photometry used the same position.  (If
    you do give include_ids, then you can look at the
    diaobject_position_id.)  If we really do provenances right, then
    this inconsistency shouldn't ever happen.

    Returns
    -------
      Json dictionary, the values of which are lists.  All the lists
      should have the same number of elements.  You can feed this into
      pandas.DataFrame (for example).  Keys:

        mjd : list of float

        band : list of str

        flux : list of float

        dflux : list of float

      If you specified include_ids, there will be three additional keys:

        id : list of str (str() of uuid)

        image_id : list of str (str() of uuid)

        template_id : list of str (str() of uuid)

        diaobject_position_id : list of str or None (str() of uuid; None means used diaobject position)

    """

    def do_the_things( self, provtag, process, diaobjectid=None ):
        with db.DBCon() as dbcon:
            if diaobjectid is None:
                provid = provtag
                diaobjectid = process
            else:
                provid = self.get_provenance_id_from_provtag( provtag, process, dbcon=dbcon )

            include_ids = False
            if flask.request.is_json:
                include_ids = ( 'include_ids' in flask.request.json ) and flask.request.json['include_ids']

            idvals = ( sql.SQL(", ") +
                       sql.SQL(", ").join( sql.Identifier('p', x) for x in [ 'id', 'image_id', 'template_id',
                                                                            'diaobject_position_id' ] )
                       if include_ids else sql.SQL( "" )
                      )
            rows, cols = dbcon.execute( sql.SQL( textwrap.dedent(
                """\
                SELECT i.mjd, i.band, p.flux, p.dflux{idvals}
                FROM diaforcedsource p
                INNER JOIN l2image i ON p.image_id=i.id
                WHERE p.diaobject_id={diaobjid}
                  AND p.provenance_id={provid}
                ORDER BY i.mjd, i.band
                """
            ) ).format( idvals=idvals, diaobjid=diaobjectid, provid=provid ) )

            return { cols[i]: [ row[i] for row in rows ] for i in range( len(cols) ) }



# ======================================================================

class SaveLightcurve( BaseView ):
    def do_the_things( self ):
        if not flask.request.is_json:
            return "Expected lightcurve info in json POST, didn't get any.", 422

        data = flask.request.json
        needed_keys = { 'id', 'provenance_id', 'diaobject_id', 'diaobject_position_id', 'band', 'filepath' }
        passed_keys = set( data.keys() )
        if not passed_keys.issubset( needed_keys ):
            return f"Unknown keys: {passed_keys - needed_keys}", 422
        if not needed_keys.issubset( passed_keys ):
            return f"Missing required keys: {needed_keys - passed_keys}", 422

        with db.DBCon( dictcursor=True ) as dbcon:
            rows = dbcon.execute( "SELECT * FROM provenance WHERE id=%(id)s", { 'id': data['provenance_id'] } )
            if len(rows) == 0:
                return f"Unknown provenance {data['provenance_id']}", 422

            dbcon.execute( ( "INSERT INTO lightcurve(id, provenance_id, diaobject_id, "
                             "  diaobject_position_id, band, filepath) "
                             "VALUES(%(id)s, %(provenance_id)s, %(diaobject_id)s, %(diaobject_position_id)s, "
                             "  %(band)s, %(filepath)s)" ),
                           data )
            dbcon.commit()

            res = dbcon.execute( "SELECT * FROM lightcurve WHERE id=%(id)s", {'id': data['id']} )
            if len(res) == 0:
                return "Something went wrong, lightcurve not saved to database", 422

        return res[0]


# ======================================================================

class GetLightcurve( BaseView ):
    def do_the_things( self, ltcvid ):
        with db.DBCon( dictcursor=True ) as dbcon:
            rows = dbcon.execute( "SELECT * FROM lightcurve WHERE id=%(id)s", { 'id': ltcvid } )
            if len(rows) == 0:
                return f"No lightcurve with id {ltcvid}", 422
            elif len(rows) > 1:
                return f"Multiple lightcurves with id {ltcvid}; this should never happen.", 422
            else:
                return rows[0]


# ======================================================================

class FindLightcurves( BaseView ):
    def do_the_things( self ):
        equalses = { 'band', 'filepath', 'diaobject_id', 'diaobject_position_id' }
        minmaxes = set()
        allowed_keys = { 'provenance', 'provenance_tag', 'process', 'order_by', 'limit', 'offset' }
        allowed_keys = allowed_keys.union( equalses )
        allowed_keys = allowed_keys.union( minmaxes )
        data = self.check_json_keys( set(), allowed_keys, minmax_keys=minmaxes )

        q = sql.SQL( "SELECT l.* FROM lightcurve l WHERE " )

        with db.DBCon( dictcursor=True ) as dbcon:
            data, provid = self.get_provenance_id( data, dbcon=dbcon )
            conditions = [ sql.SQL( "provenance_id=%(provid)s" ) ]
            subdict = { 'provid': provid }

            ( data,
              conditions,
              subdict,
              finalclause ) = self.make_sql_conditions( data,
                                                        equalses,
                                                        minmaxes=minmaxes,
                                                        conditions=conditions,
                                                        subdict=subdict )
            if len( data ) != 0:
                return f"Error, unknown parameters: {data.keys()}", 422

            q += conditions + finalclause
            return dbcon.execute( q, subdict )


# ======================================================================

class SaveSpectrum1d( BaseView ):
    def do_the_things( self ):
        needed_keys = { 'id', 'provenance_id', 'diaobject_id', 'diaobject_position_id', 'band',
                         'filepath', 'mjd_start', 'mjd_end', 'epoch' }
        allowed_keys = needed_keys
        data = self.check_json_keys( needed_keys, allowed_keys )

        keysql, subs = self.build_sql_insert( data.keys() )
        q = sql.SQL( "INSERT INTO spectrum1d(" ) + keysql + sql.SQL( ") VALUES (" ) + sql.SQL( subs ) + sql.SQL( ")" )

        with db.DBCon( dictcursor=True ) as dbcon:
            dbcon.execute( q, data )
            row = dbcon.execute( "SELECT * FROM spectrum1d WHERE id=%(id)s", {'id': data['id']} )
            dbcon.commit()

        return row


# ======================================================================

class GetSpectrum1d( BaseView ):
    def do_the_things( self, spectrumid ):
        with db.DBCon( dictcursor=True ) as dbcon:
            rows = dbcon.execute( "SELECT * FROM spectrum1d WHERE id=%(id)s", {'id': spectrumid} )
            if len(rows) == 0:
                return f"No spectrum1d with id {spectrumid}", 422
            elif len(rows) > 1:
                return f"Multiple spectrum1d with id {spectrumid}; this should never happen.", 422
            else:
                return rows[0]


# ======================================================================

class FindSpectra1d( BaseView ):
    def do_the_things( self ):
        equalses = { 'id', 'diaobject_id', 'band', 'filepath' }
        minmaxes = { 'mjd_start', 'mjd_end', 'epoch' }
        allowed_keys = { 'provenance', 'provenance_tag', 'process', 'order_by', 'limit', 'offset' }
        allowed_keys = allowed_keys.union( equalses )
        allowed_keys = allowed_keys.union( minmaxes )
        data = self.check_json_keys( set(), allowed_keys, minmax_keys=minmaxes )

        q = sql.SQL( "SELECT * FROM spectrum1d WHERE " )

        with db.DBCon( dictcursor=True ) as dbcon:
            data, provid = self.get_provenance_id( data, dbcon=dbcon )
            conditions = [ sql.SQL( "provenance_id=%(provid)s" ) ]
            subdict = { 'provid': provid }

            ( data, conditions, subdict, finalclause ) = self.make_sql_conditions( data,
                                                                                   equalses=equalses,
                                                                                   minmaxes=minmaxes,
                                                                                   conditions=conditions,
                                                                                   subdict=subdict )
            if len(data) != 0:
                return f"Error, unknown parametrs: {data.keys()}", 422

            q += conditions + finalclause
            return dbcon.execute( q, subdict )


# ======================================================================

class LetsEncrypt( flask.views.View ):
    def dispatch_request( self, f ):
        if not re.search( r'^[a-zA-Z0-9_\-\$\.]+$', f ):
            SNLogger.error( f"Got filename {f} which is invalid." )
            raise RuntimeError( "Invalid filename" )
        p = pathlib.Path( "/tmp/.well-known" ) / f
        with open(p) as ifp:
            text = ifp.read()
        return text, 200


# ======================================================================

urls = {
    "/": MainPage,
    "/test/<param>": TestEndpoint,

    "/getprovenance/<provid>": GetProvenance,
    "/getprovenance/<provid>/<process>": GetProvenance,   # provid is really a tag
    "/createprovenance": CreateProvenance,
    "/tagprovenance/<tag>/<process>/<provid>": TagProvenance,
    "/tagprovenance/<tag>/<process>/<provid>/<int:replace>": TagProvenance,
    "/provenancesfortag/<tag>": ProvenancesForTag,

    "/getl2image/<imageid>": GetL2Image,
    "/findl2images": FindL2Images,
    "/savel2image": SaveL2Image,
    "/bulksavel2images": BulkSaveL2Images,
    "/setl2imagestatus": SetL2ImageStatus,

    "/savesegmap": SaveSegmentationMap,
    "/getsegmap/<segmapid>": GetSegmentationMap,
    "/findsegmaps": FindSegmentationMap,

    "/getdiaobject/<diaobjectid>": GetDiaObject,
    "/finddiaobjects/<provid>": FindDiaObjects,
    "/finddiaobjects": FindDiaObjects,
    "/savediaobject": SaveDiaObject,
    "/getdiaobjectposition/<provid>": GetDiaObjectPosition,
    "/getdiaobjectposition/<provid>/<diaobjectid>": GetDiaObjectPosition,
    "/savediaobjectposition": SaveDiaObjectPosition,

    "/savediasource": SaveDiaSource,
    # "/savediaobjectsanddiasources": SaveDiaObjectsAndSources,
    "/getdiasource/<sourceid>": GetDiaSource,
    # # Next line, really its "getdiasourceltcv/<provid>/<diaobjectid>", but Flask needs this
    "/getdiasourcesfordiaobject/<provtag>/<process>": GetDiaSourcesForDiaObject,
    "/getdiasourcesfordiaobject/<provtag>/<process>/<diaobjectid>": GetDiaSourcesForDiaObject,

    "/savediaforcedsource": SaveDiaForcedSource,
    "/getdiaforcedsource/<sourceid>": GetDiaForcedSource,
    # Next line, really its "getdiaforcedsourceltcv/<provid>/<diaobjectid>", but Flask needs this
    "/getdiaforcedsourceltcv/<provtag>/<process>": GetDiaForcedSourceLtcv,
    "/getdiaforcedsourceltcv/<provtag>/<process>/<diaobjectid>": GetDiaForcedSourceLtcv,

    "/savelightcurve": SaveLightcurve,
    "/getlightcurve/<ltcvid>": GetLightcurve,
    "/findlightcurves": FindLightcurves,

    "/savespectrum1d": SaveSpectrum1d,
    "/getspectrum1d/<spectrumid>": GetSpectrum1d,
    "/findspectra1d": FindSpectra1d,

    "/.well-known/acme-challenge/<f>": LetsEncrypt
}
