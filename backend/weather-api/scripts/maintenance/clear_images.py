import os
import argparse
import glob

def clear_images(directory):
    """
    Deletes all image files in the specified directory.
    """
    if not os.path.exists(directory):
        print(f"[!] Directory not found: {directory}")
        return

    # Image extensions to look for
    extensions = ['*.png', '*.jpg', '*.jpeg', '*.gif', '*.bmp', '*.tiff']
    
    deleted_count = 0
    
    print(f"[*] Scanning directory: {directory} ...")
    
    all_files = []
    for ext in extensions:
        pattern = os.path.join(directory, ext)
        all_files.extend(glob.glob(pattern))
    
    total_files = len(all_files)
    if total_files == 0:
        print("[-] No image files found to delete.")
        return

    print(f"[*] Found {total_files} image files. Starting cleanup...")

    for idx, file_path in enumerate(all_files, 1):
        try:
            filename = os.path.basename(file_path)
            os.remove(file_path)
            # Calculate percentage
            percent = (idx / total_files) * 100
            print(f"[{idx}/{total_files}] ({percent:.1f}%) Deleted: {filename}")
            deleted_count += 1
        except Exception as e:
            print(f"    [!] Failed to delete {os.path.basename(file_path)}: {e}")

    print(f"[-] Cleanup complete. Total images deleted: {deleted_count}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Delete all images in a specified directory.")
    parser.add_argument("--dir", type=str, default="uploads", help="Target directory to clear (default: 'uploads')")
    
    args = parser.parse_args()
    
    # Resolve absolute path if needed, or use relative
    target_dir = os.path.abspath(args.dir)
    
    confirmation = input(f"[?] Are you sure you want to delete all images in '{target_dir}'? (y/n): ")
    if confirmation.lower() == 'y':
        clear_images(target_dir)
    else:
        print("[!] Operation cancelled.")
