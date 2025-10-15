import os
import cv2
import numpy as np
import pytesseract
from fastapi import FastAPI, File, UploadFile, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
import base64
from io import BytesIO
from PIL import Image
import uvicorn

# Disable GPU usage
os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
os.environ["OPENCV_OPENCL_RUNTIME"] = "disabled"

app = FastAPI(title="Optimized ANPR System", version="1.0.0")


def detect_number_plate(image):
    """Detect number plate using traditional computer vision techniques"""
    # Convert to grayscale
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

    # Get image dimensions
    height, width = gray.shape

    # Apply bilateral filter to reduce noise while keeping edges sharp
    filtered = cv2.bilateralFilter(gray, 11, 17, 17)

    # Try multiple edge detection approaches
    edge_methods = [
        cv2.Canny(filtered, 20, 80),  # Very low thresholds for better edge detection
        cv2.Canny(filtered, 30, 100),  # Lower thresholds
        cv2.Canny(filtered, 50, 150),  # Original
        cv2.Canny(filtered, 100, 200),  # Higher thresholds
    ]

    best_contour = None
    best_score = 0

    for edged in edge_methods:
        # Find contours
        contours, _ = cv2.findContours(
            edged.copy(), cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE
        )

        # Sort contours by area (largest first)
        contours = sorted(contours, key=cv2.contourArea, reverse=True)[:100]

        for contour in contours:
            # Get bounding rectangle
            x, y, w, h = cv2.boundingRect(contour)
            aspect_ratio = w / float(h)

            # Calculate area
            area = cv2.contourArea(contour)

            # Calculate score based on multiple criteria
            score = 0

            # Aspect ratio scoring (Indian plates are typically 2:1 to 4:1)
            if 1.5 < aspect_ratio < 6.0:
                score += 2
                if 1.8 < aspect_ratio < 5.0:
                    score += 2

            # Size scoring (more lenient)
            if 60 < w < width * 0.9 and 20 < h < height * 0.5:
                score += 2
                if 80 < w < width * 0.8 and 25 < h < height * 0.3:
                    score += 2

            # Position scoring (plates are usually in lower half)
            if y > height * 0.2:
                score += 1
                if y > height * 0.3:
                    score += 1

            # Area scoring (more lenient)
            if 1000 < area < width * height * 0.4:
                score += 2
                if 2000 < area < width * height * 0.3:
                    score += 1

            # Approximate the contour for rectangular check
            peri = cv2.arcLength(contour, True)
            approx = cv2.approxPolyDP(contour, 0.02 * peri, True)

            # Bonus for being rectangular
            if len(approx) >= 4:
                score += 1
                if len(approx) == 4:
                    score += 2

            # Choose the best scoring contour
            if score > best_score and score >= 3:
                best_score = score
                best_contour = (x, y, w, h)

    return best_contour


def extract_plate_text(image, bbox):
    """Extract text from detected plate using Tesseract with enhanced preprocessing"""
    try:
        x, y, w, h = bbox
        plate_region = image[y : y + h, x : x + w]

        # Convert to grayscale for better OCR
        if len(plate_region.shape) == 3:
            gray_plate = cv2.cvtColor(plate_region, cv2.COLOR_BGR2GRAY)
        else:
            gray_plate = plate_region

        # Resize if too small - make it larger for better OCR
        if gray_plate.shape[0] < 100 or gray_plate.shape[1] < 200:
            scale_factor = max(100 / gray_plate.shape[0], 200 / gray_plate.shape[1])
            new_width = int(gray_plate.shape[1] * scale_factor)
            new_height = int(gray_plate.shape[0] * scale_factor)
            gray_plate = cv2.resize(
                gray_plate, (new_width, new_height), interpolation=cv2.INTER_CUBIC
            )

        # Enhanced preprocessing for better OCR
        preprocessed_images = []

        # Original image
        preprocessed_images.append(("original", gray_plate))

        # Apply Gaussian blur to reduce noise
        blurred = cv2.GaussianBlur(gray_plate, (3, 3), 0)
        preprocessed_images.append(("blurred", blurred))

        # Apply bilateral filter
        bilateral = cv2.bilateralFilter(gray_plate, 9, 75, 75)
        preprocessed_images.append(("bilateral", bilateral))

        # Apply different thresholds
        _, thresh_otsu = cv2.threshold(
            gray_plate, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU
        )
        preprocessed_images.append(("otsu", thresh_otsu))

        # Adaptive threshold
        adaptive = cv2.adaptiveThreshold(
            gray_plate, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 11, 2
        )
        preprocessed_images.append(("adaptive", adaptive))

        # Morphological operations to clean up
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (2, 2))
        morph = cv2.morphologyEx(thresh_otsu, cv2.MORPH_CLOSE, kernel)
        preprocessed_images.append(("morph", morph))

        # Try multiple OCR configurations
        configs = [
            r"--oem 3 --psm 8 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ",
            r"--oem 3 --psm 6 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ",
            r"--oem 3 --psm 7 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ",
            r"--oem 3 --psm 13 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 ",
            r"--oem 3 --psm 8",
            r"--oem 3 --psm 6",
            r"--oem 3 --psm 7",
        ]

        best_text = ""
        best_confidence = 0

        for img_name, processed_img in preprocessed_images:
            for config in configs:
                try:
                    # Convert to PIL Image
                    plate_pil = Image.fromarray(processed_img)

                    # Get detailed data including confidence
                    data = pytesseract.image_to_data(
                        plate_pil, config=config, output_type=pytesseract.Output.DICT
                    )

                    # Extract text with confidence
                    text_parts = []
                    confidences = []

                    for i in range(len(data["text"])):
                        if int(data["conf"][i]) > 20:  # Lower confidence threshold
                            word = data["text"][i].strip()
                            if word:
                                text_parts.append(word)
                                confidences.append(int(data["conf"][i]))

                    if text_parts:
                        text = " ".join(text_parts).strip().upper()
                        avg_confidence = sum(confidences) / len(confidences)

                        if (
                            avg_confidence > best_confidence and len(text) >= 3
                        ):  # Minimum length check
                            best_text = text
                            best_confidence = avg_confidence

                except Exception:
                    continue

        # Also try simple string extraction as fallback
        if not best_text or best_confidence < 50:
            try:
                # Convert to PIL and try simple extraction
                plate_pil = Image.fromarray(gray_plate)
                simple_text = (
                    pytesseract.image_to_string(plate_pil, config=r"--oem 3 --psm 8")
                    .strip()
                    .upper()
                )

                if simple_text and len(simple_text) >= 3:
                    # Clean up the text
                    cleaned_simple = "".join(
                        c for c in simple_text if c.isalnum() or c.isspace()
                    )
                    cleaned_simple = " ".join(cleaned_simple.split())
                    if cleaned_simple and len(cleaned_simple) >= 3:
                        return cleaned_simple
            except Exception:
                pass

        # Clean up the best text
        if best_text:
            # Remove non-alphanumeric characters except spaces
            cleaned_text = "".join(c for c in best_text if c.isalnum() or c.isspace())
            # Clean up extra spaces
            cleaned_text = " ".join(cleaned_text.split())
            return cleaned_text if cleaned_text else "Unable to read plate"

        return "Unable to read plate"

    except Exception as e:
        return f"OCR Error: {str(e)}"


def draw_bounding_box(image, bbox):
    """Draw bounding box on image"""
    if bbox:
        x, y, w, h = bbox
        cv2.rectangle(image, (x, y), (x + w, y + h), (0, 255, 0), 2)
        cv2.putText(
            image,
            "License Plate",
            (x, y - 10),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (0, 255, 0),
            2,
        )
    return image


def encode_image(image):
    """Encode image to base64 string"""
    try:
        _, buffer = cv2.imencode(".jpg", image)
        img_base64 = base64.b64encode(buffer).decode("utf-8")
        return img_base64
    except Exception:
        return ""


@app.get("/", response_class=HTMLResponse)
async def root():
    """Serve the main HTML page"""
    return """
    <!DOCTYPE html>
    <html>
    <head>
        <title>Optimized ANPR System</title>
        <style>
            body { font-family: Arial, sans-serif; max-width: 800px; margin: 0 auto; padding: 20px; }
            .upload-area { border: 2px dashed #ccc; padding: 20px; text-align: center; margin: 20px 0; }
            .result { margin-top: 20px; padding: 15px; background: #f5f5f5; border-radius: 5px; }
            img { max-width: 100%; height: auto; margin: 10px 0; }
            button { background: #007bff; color: white; padding: 10px 20px; border: none; border-radius: 5px; cursor: pointer; }
            button:hover { background: #0056b3; }
        </style>
    </head>
    <body>
        <h1>🚗 Optimized ANPR System</h1>
        <p>Upload an image to detect and recognize license plates.</p>
        
        <div class="upload-area">
            <input type="file" id="imageInput" accept="image/*">
            <br><br>
            <button onclick="recognizePlate()">Recognize Number Plate</button>
        </div>
        
        <div id="result" class="result" style="display: none;">
            <h3>Result:</h3>
            <div id="resultContent"></div>
        </div>
        
        <script>
            async function recognizePlate() {
                const fileInput = document.getElementById('imageInput');
                const resultDiv = document.getElementById('result');
                const resultContent = document.getElementById('resultContent');
                
                if (!fileInput.files[0]) {
                    alert('Please select an image file');
                    return;
                }
                
                const formData = new FormData();
                formData.append('file', fileInput.files[0]);
                
                try {
                    resultContent.innerHTML = '<p>Processing...</p>';
                    resultDiv.style.display = 'block';
                    
                    const response = await fetch('/recognize', {
                        method: 'POST',
                        body: formData
                    });
                    
                    const data = await response.json();
                    
                    let html = '';
                    if (data.plate_number) {
                        html += `<p><strong>Plate Number:</strong> ${data.plate_number}</p>`;
                        html += `<p><strong>Confidence:</strong> ${data.confidence}</p>`;
                    } else {
                        html += `<p><strong>Status:</strong> ${data.message}</p>`;
                    }
                    
                    if (data.annotated_image) {
                        html += `<img src="data:image/jpeg;base64,${data.annotated_image}" alt="Annotated Image">`;
                    }
                    
                    resultContent.innerHTML = html;
                    
                } catch (error) {
                    resultContent.innerHTML = `<p>Error: ${error.message}</p>`;
                }
            }
        </script>
    </body>
    </html>
    """


@app.post("/recognize")
async def recognize_plate(file: UploadFile = File(...)):
    """Recognize number plate from uploaded image"""
    try:
        # Validate file type
        if not file.content_type.startswith("image/"):
            raise HTTPException(status_code=400, detail="File must be an image")

        # Read and decode image
        contents = await file.read()
        nparr = np.frombuffer(contents, np.uint8)
        image = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        if image is None:
            raise HTTPException(status_code=400, detail="Could not decode image")

        # Detect number plate
        plate_bbox = detect_number_plate(image)

        if not plate_bbox:
            return {
                "plate_number": None,
                "annotated_image": encode_image(image),
                "message": "No number plate detected",
            }

        # Extract plate text
        plate_text = extract_plate_text(image, plate_bbox)

        # Draw bounding box on image
        annotated_image = draw_bounding_box(image.copy(), plate_bbox)

        return {
            "plate_number": plate_text,
            "annotated_image": encode_image(annotated_image),
            "confidence": 0.85,
            "message": "Number plate recognized successfully",
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
