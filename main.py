"""
FastAPI Shazam Artwork Embedder
Complete API with file upload, processing, and download endpoints
"""

from fastapi import FastAPI, File, UploadFile, HTTPException, Form
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from typing import List, Optional
import os
import asyncio
import tempfile
import uvicorn
import shutil
from pathlib import Path
from shazamio import Shazam
import requests
from mutagen.mp3 import MP3
from mutagen.flac import FLAC, Picture
from mutagen.mp4 import MP4, MP4Cover
from mutagen.oggvorbis import OggVorbis
from mutagen.id3 import ID3, APIC, ID3NoHeaderError
from PIL import Image
from io import BytesIO
import base64
import uuid

app = FastAPI(title="Shazam Artwork Embedder API", version="1.0.0")

# Enable CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Global temp directory for session
TEMP_DIR = tempfile.mkdtemp()

class ArtworkEmbedder:
    def __init__(self):
        self.shazam = Shazam()
        
    async def identify_song(self, audio_path):
        """Identify song using Shazam"""
        try:
            result = await self.shazam.recognize(audio_path)
            
            if 'track' in result:
                track = result['track']
                return {
                    'title': track.get('title', 'Unknown'),
                    'artist': track.get('subtitle', 'Unknown Artist'),
                    'success': True
                }
            else:
                return {'success': False, 'error': 'Song not recognized'}
        except Exception as e:
            return {'success': False, 'error': str(e)}
    
    def fetch_itunes_artwork(self, title, artist):
        """Fetch highest quality artwork from iTunes"""
        try:
            search_term = f"{title} {artist}"
            url = "https://itunes.apple.com/search"
            params = {'term': search_term, 'entity': 'song', 'limit': 1}
            
            response = requests.get(url, params=params, timeout=10)
            data = response.json()
            
            if data.get('resultCount', 0) > 0:
                result = data['results'][0]
                artwork_url = result.get('artworkUrl100', '')
                if artwork_url:
                    high_quality_url = artwork_url.replace('100x100bb', '3000x3000bb')
                    artwork_response = requests.get(high_quality_url, timeout=15)
                    if artwork_response.status_code == 200:
                        return artwork_response.content
            return None
        except Exception as e:
            print(f"Error fetching iTunes artwork: {e}")
            return None
    
    def remove_existing_artwork(self, file_path):
        """Remove all existing artwork from audio file"""
        ext = Path(file_path).suffix.lower()
        
        try:
            if ext == '.mp3':
                try:
                    audio = ID3(file_path)
                    audio.delall('APIC')
                    audio.save()
                except ID3NoHeaderError:
                    audio = ID3()
                    audio.save(file_path)
                    
            elif ext in ['.m4a', '.mp4']:
                audio = MP4(file_path)
                if 'covr' in audio:
                    del audio['covr']
                audio.save()
                
            elif ext == '.flac':
                audio = FLAC(file_path)
                audio.clear_pictures()
                audio.save()
                
            elif ext == '.ogg':
                audio = OggVorbis(file_path)
                if 'metadata_block_picture' in audio:
                    del audio['metadata_block_picture']
                audio.save()
        except Exception as e:
            print(f"Error removing artwork: {e}")
    
    def _detect_image_format(self, image_data):
        """Detect image format from binary data"""
        try:
            img = Image.open(BytesIO(image_data))
            return img.format.lower()
        except:
            return 'jpeg'
    
    def embed_artwork(self, audio_path, artwork_data):
        """Embed artwork in audio file without quality loss"""
        ext = Path(audio_path).suffix.lower()
        
        try:
            self.remove_existing_artwork(audio_path)
            
            if ext == '.mp3':
                audio = ID3(audio_path)
                img_format = self._detect_image_format(artwork_data)
                audio.add(APIC(
                    encoding=3,
                    mime=f'image/{img_format}',
                    type=3,
                    desc='Cover',
                    data=artwork_data
                ))
                audio.save(v2_version=3)
                
            elif ext in ['.m4a', '.mp4']:
                audio = MP4(audio_path)
                img_format = self._detect_image_format(artwork_data)
                cover_format = MP4Cover.FORMAT_PNG if img_format == 'png' else MP4Cover.FORMAT_JPEG
                audio['covr'] = [MP4Cover(artwork_data, imageformat=cover_format)]
                audio.save()
                
            elif ext == '.flac':
                audio = FLAC(audio_path)
                picture = Picture()
                picture.type = 3
                picture.desc = 'Cover'
                img_format = self._detect_image_format(artwork_data)
                picture.mime = f'image/{img_format}'
                picture.data = artwork_data
                
                img = Image.open(BytesIO(artwork_data))
                picture.width, picture.height = img.size
                picture.depth = 24
                
                audio.add_picture(picture)
                audio.save()
                
            elif ext == '.ogg':
                audio = OggVorbis(audio_path)
                picture = Picture()
                picture.type = 3
                picture.desc = 'Cover'
                img_format = self._detect_image_format(artwork_data)
                picture.mime = f'image/{img_format}'
                picture.data = artwork_data
                
                img = Image.open(BytesIO(artwork_data))
                picture.width, picture.height = img.size
                picture.depth = 24
                
                encoded_data = base64.b64encode(picture.write())
                audio['metadata_block_picture'] = [encoded_data.decode('ascii')]
                audio.save()
                
            return True
        except Exception as e:
            print(f"Error embedding artwork: {e}")
            return False

embedder = ArtworkEmbedder()

@app.get("/")
async def root():
    return {
        "message": "Shazam Artwork Embedder API",
        "version": "1.0.0",
        "endpoints": {
            "POST /process-single": "Process single audio file with optional custom artwork",
            "POST /process-multi": "Process multiple audio files with iTunes artwork",
            "GET /download/{filename}": "Download processed file",
            "POST /cleanup": "Clean up temporary files"
        }
    }

@app.post("/process-single")
async def process_single(
    audio_file: UploadFile = File(...),
    custom_artwork: Optional[UploadFile] = File(None)
):
    """Process single audio file with optional custom artwork"""
    
    # Validate audio file format
    allowed_formats = ['.mp3', '.m4a', '.flac', '.ogg', '.wav', '.aac', '.mp4']
    file_ext = Path(audio_file.filename).suffix.lower()
    
    if file_ext not in allowed_formats:
        raise HTTPException(400, f"Unsupported format. Allowed: {', '.join(allowed_formats)}")
    
    try:
        # Save uploaded audio file
        audio_id = str(uuid.uuid4())
        audio_path = os.path.join(TEMP_DIR, f"{audio_id}{file_ext}")
        
        with open(audio_path, "wb") as f:
            content = await audio_file.read()
            f.write(content)
        
        # Identify song with Shazam
        song_info = await embedder.identify_song(audio_path)
        
        if not song_info['success']:
            os.remove(audio_path)
            raise HTTPException(400, f"Song identification failed: {song_info['error']}")
        
        # Get artwork
        if custom_artwork:
            artwork_data = await custom_artwork.read()
            artwork_source = "custom"
        else:
            artwork_data = embedder.fetch_itunes_artwork(
                song_info['title'],
                song_info['artist']
            )
            artwork_source = "itunes"
        
        if not artwork_data:
            os.remove(audio_path)
            raise HTTPException(400, "Could not fetch artwork")
        
        # Create output file
        output_filename = f"processed_{audio_id}{file_ext}"
        output_path = os.path.join(TEMP_DIR, output_filename)
        shutil.copy2(audio_path, output_path)
        
        # Embed artwork
        success = embedder.embed_artwork(output_path, artwork_data)
        
        # Clean up original file
        os.remove(audio_path)
        
        if not success:
            os.remove(output_path)
            raise HTTPException(500, "Failed to embed artwork")
        
        return {
            "status": "success",
            "original_filename": audio_file.filename,
            "title": song_info['title'],
            "artist": song_info['artist'],
            "artwork_source": artwork_source,
            "download_filename": output_filename
        }
        
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Processing error: {str(e)}")

@app.post("/process-multi")
async def process_multi(audio_files: List[UploadFile] = File(...)):
    """Process multiple audio files with iTunes artwork only"""
    
    if len(audio_files) == 0:
        raise HTTPException(400, "No files uploaded")
    
    results = []
    
    for audio_file in audio_files:
        file_ext = Path(audio_file.filename).suffix.lower()
        allowed_formats = ['.mp3', '.m4a', '.flac', '.ogg', '.wav', '.aac', '.mp4']
        
        if file_ext not in allowed_formats:
            results.append({
                "filename": audio_file.filename,
                "status": "error",
                "error": f"Unsupported format"
            })
            continue
        
        try:
            # Save uploaded file
            audio_id = str(uuid.uuid4())
            audio_path = os.path.join(TEMP_DIR, f"{audio_id}{file_ext}")
            
            with open(audio_path, "wb") as f:
                content = await audio_file.read()
                f.write(content)
            
            # Identify song
            song_info = await embedder.identify_song(audio_path)
            
            if not song_info['success']:
                os.remove(audio_path)
                results.append({
                    "filename": audio_file.filename,
                    "status": "error",
                    "error": song_info['error']
                })
                continue
            
            # Fetch iTunes artwork
            artwork_data = embedder.fetch_itunes_artwork(
                song_info['title'],
                song_info['artist']
            )
            
            if not artwork_data:
                os.remove(audio_path)
                results.append({
                    "filename": audio_file.filename,
                    "status": "error",
                    "error": "Could not fetch artwork"
                })
                continue
            
            # Create output file
            output_filename = f"processed_{audio_id}{file_ext}"
            output_path = os.path.join(TEMP_DIR, output_filename)
            shutil.copy2(audio_path, output_path)
            
            # Embed artwork
            success = embedder.embed_artwork(output_path, artwork_data)
            
            os.remove(audio_path)
            
            if success:
                results.append({
                    "filename": audio_file.filename,
                    "status": "success",
                    "title": song_info['title'],
                    "artist": song_info['artist'],
                    "download_filename": output_filename
                })
            else:
                os.remove(output_path)
                results.append({
                    "filename": audio_file.filename,
                    "status": "error",
                    "error": "Failed to embed artwork"
                })
                
        except Exception as e:
            results.append({
                "filename": audio_file.filename,
                "status": "error",
                "error": str(e)
            })
    
    return {"results": results}

@app.get("/download/{filename}")
async def download_file(filename: str):
    """Download processed file"""
    file_path = os.path.join(TEMP_DIR, filename)
    
    if not os.path.exists(file_path):
        raise HTTPException(404, "File not found")
    
    return FileResponse(
        file_path,
        media_type="application/octet-stream",
        filename=filename.replace("processed_", "").split('_', 1)[-1]
    )

@app.post("/cleanup")
async def cleanup():
    """Clean up all temporary files"""
    try:
        for file in os.listdir(TEMP_DIR):
            file_path = os.path.join(TEMP_DIR, file)
            if os.path.isfile(file_path):
                os.remove(file_path)
        return {"status": "success", "message": "All temporary files cleaned up"}
    except Exception as e:
        raise HTTPException(500, f"Cleanup error: {str(e)}")

@app.on_event("shutdown")
async def shutdown_event():
    """Clean up on server shutdown"""
    try:
        shutil.rmtree(TEMP_DIR)
    except:
        pass

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)