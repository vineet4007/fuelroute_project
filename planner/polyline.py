"""Decode OSRM polyline6 to [latitude, longitude] coordinates in O(n)."""
def decode_polyline6(encoded):
    if not isinstance(encoded, str):
        raise ValueError('Expected encoded polyline')
    coords = []
    values = [0, 0]
    index = 0
    while index < len(encoded):
        for axis in range(2):
            result = shift = 0
            while True:
                if index >= len(encoded) or shift > 35:
                    raise ValueError('Malformed polyline')
                chunk = ord(encoded[index]) - 63
                index += 1
                if not 0 <= chunk <= 63:
                    raise ValueError('Malformed polyline character')
                result |= (chunk & 31) << shift
                if chunk < 32:
                    break
                shift += 5
            values[axis] += ~(result >> 1) if result & 1 else result >> 1
        lat, lon = values[0] / 1e6, values[1] / 1e6
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError('Invalid polyline coordinate')
        coords.append([lat, lon])
    return coords
