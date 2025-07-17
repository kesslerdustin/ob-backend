# Partner Zone Image Optimization Script

This script optimizes all partner zone images stored in Firebase Storage by resizing them to a maximum dimension of 1500px (while maintaining aspect ratio) and compressing them to reduce file sizes.

**⚠️ Heroku-Optimized Version** - This script has been specifically optimized for Heroku's constraints including memory limits and 30-minute timeout for one-off dynos.

## Installation

First, install the required Sharp dependency:

```bash
cd backend
npm install
```

## Usage

### On Heroku (Recommended)

Run as a one-off dyno to avoid affecting your web processes:

```bash
# Dry run first to see what would be optimized
heroku run npm run optimize-images:dry-run

# Run with backups (recommended for first time)
heroku run npm run optimize-images:backup

# Standard optimization
heroku run npm run optimize-images

# Smaller file sizes (1200px max, 80% quality)
heroku run npm run optimize-images:small

# Higher quality (95% quality)
heroku run npm run optimize-images:high-quality
```

### Cleaning Up Backup Files

After successful optimization, you can clean up the backup files to free storage space:

```bash
# Preview what backup files would be deleted
heroku run npm run cleanup-backups:dry-run

# Interactive cleanup with confirmation
heroku run npm run cleanup-backups

# Delete all backups without confirmation (use with caution!)
heroku run npm run cleanup-backups:confirm
```

### Local Development

```bash
node optimize-partner-zone-images.js
node cleanup-image-backups.js --dry-run
```

### Command Line Options

- `--dry-run` - Analyze images and show what would be optimized without making any changes
- `--backup` - Create backup copies of original images before optimizing
- `--max-size=1500` - Set maximum width/height in pixels (default: 1500)
- `--quality=85` - Set JPEG quality from 1-100 (default: 85)
- `--help` - Show help message

### Examples

**Dry run to see what would be optimized:**
```bash
node optimize-partner-zone-images.js --dry-run
```

**Optimize with backups (recommended for first run):**
```bash
node optimize-partner-zone-images.js --backup
```

**Use different max size and quality:**
```bash
node optimize-partner-zone-images.js --max-size=1200 --quality=90
```

**Combine options:**
```bash
node optimize-partner-zone-images.js --backup --max-size=1200 --quality=80
```

## What the Script Does

1. **Scans Firebase Storage** for all partner zone images in the `partner-zones/` folder
2. **Groups images by partner zone** for organized processing
3. **Analyzes each image** to determine if optimization is needed:
   - Images larger than 1500px (width or height) will be resized
   - Images larger than 500KB will be compressed
   - Already optimized images are skipped
4. **Optimizes images** using Sharp library:
   - Resizes to max 1500px while maintaining aspect ratio
   - Applies format-specific compression (JPEG: 85% quality, PNG: level 6, WebP: 80% quality)
   - Uses progressive encoding for better loading
5. **Uploads optimized versions** back to Firebase Storage
6. **Provides detailed reports** on savings and processing results

### Heroku-Specific Optimizations

- **Batch Processing**: Images are processed in small batches (5 at a time) to manage memory usage
- **Timeout Management**: Automatically stops before Heroku's 30-minute timeout
- **Memory Monitoring**: Tracks memory usage and forces garbage collection
- **Progressive Cleanup**: Immediately removes temporary files to free memory
- **Resumable**: Can be run multiple times - skips already optimized images

## Backup Management

The package includes a companion script to manage backup files:

- **Find Backups**: Automatically locates all `.backup.*` files in partner zones
- **Safe Deletion**: Interactive confirmation before deleting
- **Dry Run Mode**: Preview what would be deleted
- **Organized Reports**: Groups backups by partner zone
- **Storage Recovery**: Shows how much space will be freed

## Safety Features

- **Dry run mode** lets you preview changes before applying them
- **Backup option** creates copies of originals before optimization
- **Automatic cleanup** of temporary files
- **Error handling** continues processing other images if one fails
- **Skip logic** avoids re-processing already optimized images

## Expected Results

Typical savings you can expect:
- **Large photos (>2MB)**: 60-80% size reduction
- **Medium photos (500KB-2MB)**: 30-50% size reduction
- **Small photos (<500KB)**: Usually skipped (already optimized)
- **Oversized images (>1500px)**: Significant size reduction through resizing

### Backup Storage Usage

When using `--backup` option:
- **Backup files**: Same size as original files (before optimization)
- **Storage doubling**: Temporarily doubles storage usage during optimization
- **Cleanup benefit**: Backup cleanup can free significant space (20-30MB+ typical)

## Output

The script provides detailed progress information:
- Lists all partner zones and image counts
- Shows progress for each image with before/after dimensions and file sizes
- Provides savings percentages for each optimization
- Summarizes results by partner zone and overall

## Requirements

- Node.js 18+
- Firebase Admin SDK access
- Proper environment variables configured (.env file)
- Sharp image processing library (installed via npm)

## Troubleshooting

**Error: "Sharp not found"**
- Run `npm install` in the backend directory or deploy the updated package.json to Heroku

**Error: "Firebase permission denied"**
- Check your Firebase Admin SDK credentials
- Ensure the service account has Storage Admin permissions

**Heroku timeout (H12 error)**
- This is expected for large image collections - the script automatically stops before timeout
- Run the script again to continue processing remaining images
- Already optimized images will be skipped automatically

**Heroku memory issues (R14/R15 errors)**
- The script is already optimized for Heroku's memory limits
- If issues persist, try reducing batch size in the script config
- Consider upgrading to a higher Heroku dyno type temporarily

**Script stops early**
- This is normal behavior on Heroku to avoid timeout
- Simply run the script again to continue with remaining images
- The script remembers which images were already processed

**Images not found**
- Verify the `partnerZonePrefix` in the script matches your storage structure
- Default is `partner-zones/`

**Backup cleanup issues**
- Use `--dry-run` first to see what backups exist
- Backup files have `.backup.` in their filename (e.g., `image.backup.jpg`)
- If no backups found, you may have run optimization without `--backup` flag

## Heroku Best Practices

1. **Always run as one-off dyno**: Use `heroku run` to avoid affecting web processes
2. **Start with dry run**: Use `--dry-run` to understand the scope before processing
3. **Use backups for first run**: Use `--backup` option for safety
4. **Clean up backups after success**: Run `cleanup-backups` to free storage space
5. **Monitor costs**: One-off dyno usage can add up - check your Heroku billing
6. **Run during low traffic**: Schedule during off-peak hours to avoid resource competition 