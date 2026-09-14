import inspect
import sys
import os

try:
    import gltf.converter
    print("Successfully imported gltf.converter")
    
    # Check if it's a function or a method of Converter class
    if hasattr(gltf.converter, 'get_buffer_from_accessor'):
        print("Found 'get_buffer_from_accessor' as module function.")
        src = inspect.getsource(gltf.converter.get_buffer_from_accessor)
        print("--- SOURCE START ---")
        print(src)
        print("--- SOURCE END ---")
    elif hasattr(gltf.converter.Converter, 'get_buffer_from_accessor'):
        print("Found 'get_buffer_from_accessor' as Converter method.")
        src = inspect.getsource(gltf.converter.Converter.get_buffer_from_accessor)
        print("--- SOURCE START ---")
        print(src)
        print("--- SOURCE END ---")
    else:
        print("Could not find 'get_buffer_from_accessor' in gltf.converter module or Converter class")
        # List attributes to help debug
        print("Attributes of gltf.converter:", dir(gltf.converter))

except ImportError as e:
    print(f"Failed to import gltf: {e}")
except Exception as e:
    print(f"Error inspecting: {e}")
