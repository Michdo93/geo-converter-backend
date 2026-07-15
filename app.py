import os
import io
import json
from flask import Flask, request, send_file, jsonify
from flask_cors import CORS
import gpxpy
import gpxpy.gpx
from fastkml import kml
from shapely.geometry import LineString, Point

app = Flask(__name__)
CORS(app, resources={r"/*": {"origins": "*"}})

MIME_TYPES = {
    'gpx': 'application/gpx+xml',
    'kml': 'application/vnd.google-earth.kml+xml',
    'geojson': 'application/geo+json'
}

def parse_to_points(file_bytes, source_format):
    """Parst die Eingabedatei und gibt eine Liste von (lat, lon, ele) Tupeln zurück."""
    points = []
    
    if source_format == 'gpx':
        gpx = gpxpy.parse(file_bytes.decode('utf-8'))
        for track in gpx.tracks:
            for segment in track.segments:
                for point in segment.points:
                    points.append((point.latitude, point.longitude, point.elevation or 0.0))
        # Falls es keine Tracks, aber Wegpunkte gibt
        if not points:
            for waypoint in gpx.waypoints:
                points.append((waypoint.latitude, waypoint.longitude, waypoint.elevation or 0.0))
                
    elif source_format == 'geojson':
        data = json.loads(file_bytes.decode('utf-8'))
        # Wir suchen nach LineString oder Point-Features
        if data.get('type') == 'FeatureCollection':
            for feature in data.get('features', []):
                geom = feature.get('geometry', {})
                geom_type = geom.get('type')
                coords = geom.get('coordinates', [])
                if geom_type == 'LineString':
                    for c in coords:
                        points.append((c[1], c[0], c[2] if len(c) > 2 else 0.0))
                elif geom_type == 'Point':
                    points.append((coords[1], coords[0], coords[2] if len(coords) > 2 else 0.0))
                    
    elif source_format == 'kml':
        k = kml.KML()
        k.from_string(file_bytes)
        # Rekursive Funktion zum Extrahieren von Geometrien aus KML-Dokumenten
        def extract_coords(element):
            pts = []
            if hasattr(element, 'features'):
                for feature in element.features():
                    pts.extend(extract_coords(feature))
            if hasattr(element, 'geometry') and element.geometry:
                geom = element.geometry
                if isinstance(geom, LineString):
                    for c in geom.coords:
                        pts.append((c[1], c[0], c[2] if len(c) > 2 else 0.0))
                elif isinstance(geom, Point):
                    pts.append((geom.y, geom.x, geom.z if geom.has_z else 0.0))
            return pts
        points = extract_coords(k)
        
    else:
        raise ValueError(f"Quellformat {source_format} wird nicht unterstützt.")
        
    if not points:
        raise ValueError("Keine gültigen Geokoordinaten oder Tracks in der Datei gefunden.")
    return points


@app.route('/convert', methods=['POST'])
def convert_geo():
    if 'file' not in request.files:
        return jsonify({"error": "Keine Datei hochgeladen"}), 400
    
    file = request.files['file']
    target_format = request.form.get('target_format', '').lower().strip()
    
    if file.filename == '' or not target_format:
        return jsonify({"error": "Ungültige Parameter"}), 400

    filename, file_extension = os.path.splitext(file.filename)
    source_format = file_extension.lower().replace('.', '')

    if source_format == target_format:
        return jsonify({"error": "Quell- und Zielformat sind identisch."}), 400

    try:
        file_bytes = file.read()
        
        # 1. Koordinaten einlesen (Zwischenformat erzeugen)
        points = parse_to_points(file_bytes, source_format)
        
        # 2. In Zielformat transformieren
        output_buffer = io.BytesIO()
        
        if target_format == 'gpx':
            gpx = gpxpy.gpx.GPX()
            gpx_track = gpxpy.gpx.GPXTrack()
            gpx.tracks.append(gpx_track)
            gpx_segment = gpxpy.gpx.GPXTrackSegment()
            gpx_track.segments.append(gpx_segment)
            
            for lat, lon, ele in points:
                gpx_segment.points.append(gpxpy.gpx.GPXTrackPoint(lat, lon, elevation=ele))
                
            output_buffer.write(gpx.to_xml().encode('utf-8'))
            
        elif target_format == 'geojson':
            geojson_data = {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {},
                        "geometry": {
                            "type": "LineString",
                            "coordinates": [[lon, lat, ele] for lat, lon, ele in points]
                        }
                    }
                ]
            }
            output_buffer.write(json.dumps(geojson_data, indent=4).encode('utf-8'))
            
        elif target_format == 'kml':
            # Einfaches, super-kompatibles KML manuell bauen (KML-Bibliotheken neigen oft zu Overhead)
            kml_str = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <name>{filename}</name>
    <Placemark>
      <name>Umgerechnete Route</name>
      <LineString>
        <tessellate>1</tessellate>
        <coordinates>
"""
            for lat, lon, ele in points:
                kml_str += f"          {lon},{lat},{ele}\n"
            kml_str += """        </coordinates>
      </LineString>
    </Placemark>
  </Document>
</kml>"""
            output_buffer.write(kml_str.encode('utf-8'))
            
        else:
            return jsonify({"error": f"Zielformat {target_format} nicht unterstützt."}), 400

        output_buffer.seek(0)
        mime = MIME_TYPES.get(target_format, 'application/octet-stream')

        return send_file(
            output_buffer,
            mimetype=mime,
            as_attachment=True,
            download_name=f"{filename}.{target_format}"
        )

    except Exception as e:
        return jsonify({"error": f"Fehler bei der Konvertierung: {str(e)}. Bitte stelle sicher, dass die Datei gültige Routen- oder Trackdaten enthält."}), 500

if __name__ == '__main__':
    app.run(port=8080)
