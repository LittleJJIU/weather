import os
import sys
import shutil

def patch_file():
    # Resolve the active interpreter's package directory instead of a user path.
    import sysconfig
    target_file = os.path.join(sysconfig.get_path("purelib"), "gltf", "converter.py")

    if not os.path.exists(target_file):
        print(f"ERROR: File not found at {target_file}")
        # Try to find it relative to current python if path differs
        try:
            import site
            pkgs = site.getsitepackages()
            found = False
            for p in pkgs:
                candidate = os.path.join(p, "gltf", "converter.py")
                if os.path.exists(candidate):
                    print(f"INFO: Found file at alternative path: {candidate}")
                    target_file = candidate
                    found = True
                    break
            if not found:
                print("Could not auto-locate gltf/converter.py. Please edit script with correct path.")
                return
        except:
            return

    print(f"Processing: {target_file}")
    
    # Backup
    backup_path = target_file + ".bak"
    if not os.path.exists(backup_path):
        try:
            shutil.copy2(target_file, backup_path)
            print(f"Backed up to {backup_path}")
        except PermissionError:
            print("ERROR: Permission denied creating backup. Run as Administrator.")
            return
    
    try:
        with open(target_file, 'r', encoding='utf-8') as f:
            content = f.read()
    except PermissionError:
        print("ERROR: Permission denied reading file. Run as Administrator.")
        return
    
    # The snippet to find
    # Based on: return list(map(convertfn, struct.iter_unpack(f'<{formatstr}', buffdata)))
    search_str = "struct.iter_unpack(f'<{formatstr}', buffdata)"
    replace_str = "struct.iter_unpack(f'<{formatstr}', bytes(buffdata))"
    
    if search_str in content:
        new_content = content.replace(search_str, replace_str)
        try:
            with open(target_file, 'w', encoding='utf-8') as f:
                f.write(new_content)
            print("SUCCESS: Patched 'buffdata' to 'bytes(buffdata)'")
        except PermissionError:
            print("ERROR: Permission denied writing file. Run as Administrator.")
    elif replace_str in content:
        print("INFO: File already patched.")
    else:
        print("WARNING: Cound not find exact search string. Trying partial match...")
        # Fallback for slight variations
        search_str_2 = ", buffdata)))"
        replace_str_2 = ", bytes(buffdata))))"
        
        if search_str_2 in content:
             new_content = content.replace(search_str_2, replace_str_2)
             try:
                 with open(target_file, 'w', encoding='utf-8') as f:
                    f.write(new_content)
                 print("SUCCESS: Patched (Partial Match)")
             except PermissionError:
                 print("ERROR: Permission denied writing file. Run as Administrator.")
        else:
             print("ERROR: Could not find code to patch. Please manually check line ~540.")

if __name__ == "__main__":
    patch_file()
