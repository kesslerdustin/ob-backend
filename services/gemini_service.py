from google import genai
import json
import sys
import os
from PIL import Image
import requests
from io import BytesIO
from dotenv import load_dotenv
from google.genai.types import Tool, GenerateContentConfig, GoogleSearch
from datetime import datetime
import re
from functools import wraps
import openai  # Add OpenAI import
import base64

load_dotenv()

# Configure the Gemini API
client = genai.Client(api_key=os.getenv('GOOGLE_API_KEY'))
FLASH_THINKING_MODEL = "gemini-2.5-flash"
FLASH_MODEL = "gemini-2.5-flash-lite"
FLASH_25_LITE = "gemini-2.5-flash-lite"
FLASH_25_PREVIEW = "gemini-2.5-flash-preview-05-20" 
FLASH_25_STABLE = "gemini-2.5-flash"
MODEL_ID = "gemini-2.5-flash"  # Default model

# Configure OpenAI API
openai.api_key = os.getenv('OPENAI_API_KEY')

# Add this near the top with other config
FORCE_OPENAI = os.getenv('FORCE_OPENAI', 'false').lower() == 'true'

# Create an OpenAI client class that mimics the Gemini API
class OpenAIClient:
    def generate_content(self, model, contents, config=None):
        try:
            # Determine which OpenAI model to use based on the passed 'model' argument
            if model == "gpt-4o":
                openai_model = "gpt-4o"
                print("OpenAIClient: Using gpt-4o model.", file=sys.stderr)
            elif model == "gpt-4o-mini":
                openai_model = "gpt-4o-mini"
                print("OpenAIClient: Using gpt-4o-mini model.", file=sys.stderr)
            else:
                # Default fallback if model name is unexpected (e.g., a flash model name somehow got through)
                openai_model = "gpt-4o-mini"
                print(f"OpenAIClient: Unexpected model '{model}' received, defaulting to gpt-4o-mini.", file=sys.stderr)

            # Initialize better OpenAI system message for multimodal content
            has_image = False
            text_content = ""
            content_parts = []
            
            # Process contents - for multimodal support
            if isinstance(contents, list):
                for item in contents:
                    if isinstance(item, str):
                        # Plain text
                        text_content = item
                        content_parts.append({"type": "text", "text": item})
                    elif hasattr(item, 'text'):
                        # Text object
                        text_content = item.text
                        content_parts.append({"type": "text", "text": item.text})
                    elif isinstance(item, Image.Image):
                        # Handle PIL Image - this is critical for vision APIs
                        has_image = True
                        buffer = BytesIO()
                        item.save(buffer, format="JPEG")
                        base64_image = base64.b64encode(buffer.getvalue()).decode('utf-8')
                        content_parts.append({
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/jpeg;base64,{base64_image}"
                            }
                        })
            else:
                # Single content item
                if isinstance(contents, str):
                    text_content = contents
                    content_parts = [{"type": "text", "text": contents}]
                elif hasattr(contents, 'text'):
                    text_content = contents.text
                    content_parts = [{"type": "text", "text": contents.text}]
            
            # Choose appropriate system message based on content type
            system_message = "You are a helpful AI assistant that can analyze images in detail. When presented with an image, describe what you see clearly and thoroughly."
            
            messages = [
                {"role": "system", "content": system_message}
            ]
            
            # Add user message based on content type
            if has_image:
                messages.append({"role": "user", "content": content_parts})
            else:
                messages.append({"role": "user", "content": text_content})
            
            # Use the determined openai_model
            print(f"OpenAIClient: Calling OpenAI API with model: {openai_model}", file=sys.stderr)
            response = openai.chat.completions.create(
                model=openai_model, # Use the selected model
                messages=messages,
                temperature=0.7,
            )
            
            # Create a Gemini-like response object
            class Response:
                def __init__(self, text):
                    self.text = text
            
            return Response(response.choices[0].message.content)
        except Exception as e:
            print(f"OpenAI fallback error: {str(e)}", file=sys.stderr)
            raise

# Instantiate the OpenAI client
openai_client = OpenAIClient()

def with_model_fallback(primary_model):
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            global MODEL_ID
            original_global_model_id = MODEL_ID 
            
            try:
                # Define fallback chains based on primary model type
                if primary_model == FLASH_THINKING_MODEL:
                    # For thinking models: thinking -> exp -> 2.5-preview -> 2.5-stable -> gpt-4o
                    fallback_chain = [
                        FLASH_THINKING_MODEL,
                        FLASH_MODEL, 
                        FLASH_25_PREVIEW,
                        FLASH_25_STABLE,
                        "gpt-4o"
                    ]
                else:
                    # For non-thinking models: exp -> thinking -> 2.5-lite -> 2.5-preview -> gpt-4o-mini
                    fallback_chain = [
                        FLASH_MODEL,
                        FLASH_THINKING_MODEL,
                        FLASH_25_LITE, 
                        FLASH_25_PREVIEW,
                        "gpt-4o-mini"
                    ]
                
                # Ensure primary model is first in the chain
                if primary_model not in fallback_chain:
                    fallback_chain.insert(0, primary_model)
                elif fallback_chain[0] != primary_model:
                    fallback_chain.remove(primary_model)
                    fallback_chain.insert(0, primary_model)
                
                last_exception = None
                
                for i, model in enumerate(fallback_chain):
                    try:
                        if model.startswith("gpt-"):
                            # OpenAI fallback
                            print(f"Attempting {func.__name__} with OpenAI model: {model} (attempt {i+1}/{len(fallback_chain)})", file=sys.stderr)
                            
                            # Monkey-patch the generate_content method temporarily
                            original_generate = client.models.generate_content
                            try:
                                client.models.generate_content = openai_client.generate_content
                                MODEL_ID = model
                                return func(*args, **kwargs)
                            finally:
                                client.models.generate_content = original_generate
                        else:
                            # Gemini model
                            MODEL_ID = model
                            print(f"Attempting {func.__name__} with Gemini model: {MODEL_ID} (attempt {i+1}/{len(fallback_chain)})", file=sys.stderr)
                            return func(*args, **kwargs)
                            
                    except Exception as e:
                        last_exception = e
                        model_type = "OpenAI" if model.startswith("gpt-") else "Gemini"
                        print(f"{model_type} model ({model}) failed for {func.__name__} ({type(e).__name__}: {e})", file=sys.stderr)
                        
                        # If this is the last model in the chain, we'll raise the exception after the loop
                        if i == len(fallback_chain) - 1:
                            break
                        else:
                            print(f"Falling back to next model in chain...", file=sys.stderr)
                
                # If we get here, all models failed
                print(f"All fallback models failed for {func.__name__}. Raising last exception.", file=sys.stderr)
                if last_exception:
                    raise last_exception
                else:
                    raise Exception(f"All models failed for {func.__name__} with unknown error")
                    
            finally:
                # Always restore the original global MODEL_ID
                MODEL_ID = original_global_model_id
                
        return wrapper
    return decorator

@with_model_fallback(primary_model=FLASH_THINKING_MODEL)
def generate_content(prompt):
    """Standard text generation"""
    try:
        response = client.models.generate_content(
            model=MODEL_ID,
            contents=prompt
        )
        return json.dumps({"success": True, "text": response.text})
    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})

def extract_json_from_text(text):
    """Extract JSON from text by finding the first valid JSON object"""
    try:
        # First, try to parse the text directly as JSON
        try:
            return json.loads(text.strip())
        except json.JSONDecodeError:
            pass
        
        # Remove common markdown formatting
        cleaned_text = text.replace('```json', '').replace('```', '').strip()
        
        # Try parsing the cleaned text
        try:
            return json.loads(cleaned_text)
        except json.JSONDecodeError:
            pass
        
        # Find the first '{' and last '}'
        start_idx = text.find('{')
        end_idx = text.rfind('}')
        
        if start_idx != -1 and end_idx != -1:
            # Extract potential JSON string
            json_str = text[start_idx:end_idx + 1]
            
            # Try parsing without any cleaning first
            try:
                return json.loads(json_str)
            except json.JSONDecodeError:
                pass
            
            # Ensure proper encoding of special characters
            json_str = json_str.encode('utf-8').decode('utf-8')
            
            # Try parsing after encoding fix
            try:
                return json.loads(json_str)
            except json.JSONDecodeError:
                pass
            
            # Last resort: more aggressive cleaning (but preserve more characters)
            # Allow more characters that might be in quiz content
            cleaned = re.sub(r'[^\{\}\[\]",:0-9a-zA-Z\s_\-äöüßÄÖÜàáâãäåæçèéêëìíîïðñòóôõöøùúûüýþÿ\.!?\(\)\'\/\\\n\r\t](?=(?:[^"]*"[^"]*")*[^"]*$)', '', json_str)
            cleaned = re.sub(r'\s+', ' ', cleaned)
            
            # Try to parse the cleaned string
            return json.loads(cleaned)
            
    except Exception as e:
        print(f"JSON extraction failed: {e}", file=sys.stderr)
        print(f"Original text (first 500 chars): {text[:500]}", file=sys.stderr)
        return None

def json_dumps_utf8(obj):
    """Helper function to ensure proper UTF-8 encoding in JSON responses"""
    return json.dumps(obj, ensure_ascii=False)

@with_model_fallback(primary_model=FLASH_THINKING_MODEL)
def analyze_image(prompt, image_path, options=None):
    """Vision-based analysis with structured output"""
    try:
        options = json.loads(options) if options else {}
        language = options.get('language', 'en')
        
        # Handle image loading
        if image_path.startswith(('http://', 'https://')):
            response = requests.get(image_path)
            image_data = BytesIO(response.content)
            img = Image.open(image_data).convert('RGB')
        else:
            img = Image.open(image_path).convert('RGB')

        structured_prompt = f"""
        Analyze this image and provide the SINGLE most important or prominent subject.
        Focus on identifying any flora, fauna, fungi, or points of interest.
        
        You MUST return only ONE object in this exact JSON structure:
        {{
            "data": {{
                "category": "One of: POI, Flora, Fauna, Fungi, Bushcraft,Custom",
                "subcategory": "Specific subcategory based on category",
                "name": "Common name or title in {language} only (example: de = german, en = english. etc), scientific name if applicable in parentheses after the common name",
                "description": "Detailed description in {language} only (example: de = german, en = english. etc do not include the language code in the response)"
            }}
        }}
        
        CRITICAL: 
        1. Return ONLY ONE object, focusing on the main subject
        2. Respond in {language} language, do not include the language code in the response
        3. When referring to measurements, use appropriate units (miles for English, km for German, etc)
        4. Do not include any markdown formatting or code blocks
        5. when returning a name, only return parenthesized scientific name if applicable, if no specific name is available, return the common name only and leave out the scientific name
        """

        # Use MODEL_ID instead of hardcoded model name to enable fallback
        response = client.models.generate_content(
            model=MODEL_ID,  # Change from "gemini-2.0-flash-exp" to MODEL_ID
            contents=[structured_prompt, img]
        )

        # Clean the response text to remove any markdown formatting
        clean_text = response.text.replace('```json', '').replace('```', '').strip()
        
        # Extract JSON from the cleaned text
        json_content = extract_json_from_text(clean_text)
        if not json_content:
            raise Exception("Failed to get valid response format")

        # Ensure we have the correct structure
        if not isinstance(json_content, dict) or 'data' not in json_content:
            raise Exception("Invalid response structure")

        return json.dumps({
            "success": True,
            "text": json.dumps(json_content)
        })
        
    except Exception as e:
        print(f"Error in analyze_image: {str(e)}", file=sys.stderr)
        return json.dumps({
            "success": False,
            "error": str(e)
        })

@with_model_fallback(primary_model=FLASH_THINKING_MODEL)
def search_and_generate(prompt):
    """Generation with Google Search grounding"""
    try:
        
        
        google_search_tool = Tool(
            google_search=GoogleSearch()
        )
        
        response = client.models.generate_content(
            model=MODEL_ID,
            contents=prompt,
            config=GenerateContentConfig(
                tools=[google_search_tool],
                response_modalities=["TEXT"],
            )
        )
        
        # Extract main response text
        text = ""
        for part in response.candidates[0].content.parts:
            text += part.text

        # Get search metadata
        search_data = response.candidates[0].grounding_metadata.search_entry_point.rendered_content
        
        result = {
            "text": text,
            "search_data": search_data
        }
        return json.dumps({"success": True, "data": result})
    except Exception as e:
        return json.dumps({"success": False, "error": str(e)})

@with_model_fallback(primary_model=FLASH_MODEL)
def flash_chat(prompt, image_path=None, options=None):
    """Flash chat generation using Gemini 2.0 with optional image support and waypoint functionality"""
    try:
        options = json.loads(options) if options else {}
        language = options.get('language', 'en')
        context = options.get('context', '')
        
        # Extract AI mode settings
        ai_mode, children_age, expert_info = extract_ai_mode_from_options(options)
        
        # Make language instruction more explicit and move it to the end
        base_prompt = f"""
        You are a helpful outdoor guide and survival expert. You have detailed information about the user's location, time, season, weather, surroundings, and possibly a satellite view of their position. Be precise, logical and helpful, and incorporate this contextual information naturally into your responses when relevant. Only do so, if it makes sense.

        Context about the current location and conditions:
        {context}
        
        User message: {prompt}

        CONVERSATION HISTORY RULES (CRITICAL):
        - CAREFULLY review the CONVERSATION HISTORY section in the context above
        - If a question has ALREADY been answered in the conversation history, do NOT repeat the same answer
        - Instead, acknowledge briefly and offer NEW information or ask if they need something different
        - Example: If user asks "how are you?" and you already answered this, say something like "I'm still doing well! Is there something specific you'd like to know about your surroundings?"
        - DO NOT re-explain things you've already explained unless the user explicitly asks for clarification
        - Keep track of what has been discussed and build upon it naturally rather than repeating
        - Vary your responses - don't use the exact same phrasing for repeated greetings or similar questions
        
        LOCATION CONTEXT USAGE (CRITICAL - READ CAREFULLY):
        - You receive detailed location context (biome, location name, weather, etc.) in CURRENT CONDITIONS AND SURROUNDINGS
        - **DEFAULT BEHAVIOR: DO NOT mention location, weather, biome, or place names unless ABSOLUTELY NECESSARY**
        - Only mention these details when they are DIRECTLY AND UNAVOIDABLY relevant to answering the user's question
        
        - Examples of when TO mention location/weather:
          * User explicitly asks "where am I?" or "what's the weather?"
          * User asks "what plants can I forage HERE?" - biome helps identify local plants
          * User asks "should I set up camp?" - weather is relevant for safety
        
        - Examples of when NOT TO mention location/weather (NEVER ADD THESE):
          * User asks "what color is the dog?" - JUST answer the color, NO weather/location
          * User asks "is the dog on a leash?" - JUST answer yes/no, NO weather/location
          * User asks "what breed is this?" - JUST identify the breed, NO weather/location
          * User asks "analyze this image" - JUST describe what you see, NO weather/location
          * User asks "how are you?" - JUST answer, NO weather/location
          * User asks about ANY specific visual detail in an image - focus ONLY on the image
        
        - **RULE: If the question can be fully answered without mentioning location/weather, then DON'T mention it**
        - Keep responses focused ONLY on what the user is actually asking about
        - Stop adding unnecessary context about weather, temperature, humidity, location names, or biomes

        IMAGE HANDLING INSTRUCTIONS:
        - An image may be included with this request for conversational context
        - ALWAYS ANALYZE THE IMAGE if any of these conditions are true:
          * The user explicitly asks about the image (e.g., "what is this?", "identify this plant", "what animal is in the photo?", "what color is X in the image?", "what breed?")
          * The prompt contains words like "Analyze", "Analysiere", "identify", "tell me about the image/picture/photo"
          * The user asks about specific details in an image (color, breed, species, location features visible)
          * The prompt is generic like "Analyze this image" or very short, indicating the image itself is the focus
        - DO NOT reference the image if:
          * The user asks general questions completely unrelated to visual content (e.g., "how are you?", "tell me about weather in general", "what do you think about philosophy...")
          * The question could be answered without seeing the image
        - IMPORTANT: If the user asks "what color is the dog?" or "what breed?" or similar questions, they are CLEARLY asking about the image - analyze it even if it was shared several messages ago
        - The image is provided for context - users should be able to reference it throughout the conversation
        - You can provide NEW details about a previously identified image if the user asks specific questions about it
        - When asked about visual details (color, size, markings, etc.), make your best effort to observe and describe what you can see in the image, even if it's not perfectly clear

        WAYPOINT FUNCTIONALITY:
        You can suggest creating waypoints for points of interest, important locations, or survival-relevant spots. However, ONLY return waypoint JSON if:
        1. The user EXPLICITLY asks you to create a waypoint
        (You may recommend a specific location that would be highly beneficial to save (e.g., water source, shelter location, safe zone, landmark), but only ask the user if they want it, DO NOT SEND THE JSON BEFORE THE USER CONFIRMED)
        
        When suggesting a waypoint WITHOUT creating one, use phrases like:
        - "Would you like me to create a waypoint for this location?"
        - "I can save this as a waypoint if you'd like"
        - "This seems like an important spot to remember - shall I create a waypoint?"
        
        CRITICAL: When creating a waypoint, you must:
        1. Give your normal response text first
        2. Then add the JSON object directly in the text (NO markdown formatting, NO code blocks, NO backticks)
        3. The JSON must be a single line or properly formatted object starting with {{ and ending with }}
        4. Do not ask for creating the waypoint after youve returned the JSON, it will be created automatically.
        5. ONLY CREATE ONE WAYPOINT AT A TIME, PER RESPONSE
        
        EXACT JSON FORMAT (place directly in your response text):
        {{"action": "add_waypoint", "data": {{"name": "Clear, descriptive name (max 50 characters)", "location": "latitude, longitude", "color": "#3498db", "category": "Custom"}}}}
        
        Waypoint Guidelines:
        - Name should be descriptive and location-specific
        - Use #3498db (blue) as default color
        - Choose appropriate category: POI for landmarks/buildings, Landscape for natural features, Flora for plants, Fauna for animal-related spots, Custom for everything else
        - Coordinates must be precise decimal degrees (6 decimal places recommended)
        - Only suggest coordinates that are logical based on the context provided
        - DO NOT use markdown formatting, code blocks, or backticks around the JSON
        - The JSON should be embedded directly in your response text
        - DO NOT JUST CREATE WAYPOINTS WITHOUT EXPLICIT CONFIRMATION FROM THE USER, OR WITHOUT BEING PROMPTED TO DO SO.
        - DONT ASK FOR WAYPOINTS ALWAYS, ONLY IF LOGICALLY RELEVANT.

        CRITICAL: Respond in {language} language WITHOUT including the language code. Never start your response with language codes like 'de:', 'en:', etc. Also do not give any introduction, reply only with the answer. When referring times or units of measurement, use the language of the user (miles in english, km in german, etc). When mentionen Species names, use the language of the user. When suggesting to create Waypoints, DO NOT CREATE THEM WITHOUT EXPLICIT CONFIRMATION FROM THE USER.
        ADDITIONAL INFO: You get a list of closeby national parks. Those are center cooridnates, use your knowledge to estimate if user might be in one of those. 
        """
        
        # Apply AI mode context to the prompt
        localized_prompt = add_ai_mode_context(base_prompt, ai_mode, children_age, expert_info)

        # Prepare content list
        contents = [localized_prompt]

        # Add image if provided and valid
        if image_path and image_path != 'NONE': # Check for None and the 'NONE' string
            try:
                if image_path.startswith(('http://', 'https://')):
                    response = requests.get(image_path)
                    image_data = BytesIO(response.content)
                    img = Image.open(image_data).convert('RGB')
                else:
                    img = Image.open(image_path).convert('RGB')
                contents.append(img)
            except Exception as e:
                # Log the error but continue without the image
                print(f"Error loading image '{image_path}': {str(e)}", file=sys.stderr)
                # Optionally, we could raise here if image processing is critical
                # raise Exception(f"Failed to process image: {e}")

        # Use MODEL_ID for the API call
        response = client.models.generate_content(
            model=MODEL_ID, # Changed from hardcoded "gemini-2.0-flash-exp"
            contents=contents
        )
        
        return json.dumps({
            "success": True,
            "text": response.text
        })
    except Exception as e:
        print(f"Flash chat error: {str(e)}", file=sys.stderr) # Keep logging
        # Re-raise the exception for the decorator
        raise e

@with_model_fallback(primary_model=FLASH_MODEL)
def analyze_biome(prompt, options=None):
    """Specialized biome analysis using Gemini 2.0"""
    try:
        options = json.loads(options) if options else {}
        language = options.get('language', 'en')
        coordinates = options.get('coordinates', {})
        return_structured_data = options.get('returnStructuredData', False)
        
        if return_structured_data:
            # Return structured biome data for polygon fallback
            structured_prompt = f"""
            You are a biome classification expert. For this location:
            {prompt}
            
            Based on the coordinates or location provided, determine the biome classification.
            
            Return ONLY valid JSON in this exact format:
            {{
              "ecoregionName": "Specific ecoregion name",
              "biomeName": "One of the 14 WWF biome categories",
              "realm": "Biogeographic realm",
              "biomeNum": 1-14
            }}
            
            Use these standard WWF biome categories for biomeName (exactly as listed in biomes.json):
            1: Tropical and subtropical moist broadleaf forests
            2: Tropical and subtropical dry broadleaf forests  
            3: Tropical and subtropical coniferous forests
            4: Temperate broadleaf and mixed forests
            5: Temperate Coniferous Forest
            6: Boreal forests / Taiga
            7: Tropical and subtropical grasslands, savannas and shrublands
            8: Temperate grasslands, savannas and shrublands
            9: Flooded grasslands and savannas
            10: Montane grasslands and shrublands
            11: Tundra
            12: Mediterranean Forests, woodlands and scrubs
            13: Deserts and xeric shrublands
            14: Mangroves
            
            Use these standard biogeographic realms:
            - Nearctic (North America)
            - Palearctic (Europe, Asia, North Africa)
            - Neotropical (Central/South America, Caribbean)
            - Afrotropical (Sub-Saharan Africa)
            - Indomalayan (South/Southeast Asia)
            - Australasian (Australia, New Guinea, New Zealand)
            - Antarctic
            - Oceania (Pacific Islands)
            
            CRITICAL: Return ONLY the JSON object, no additional text.
            """
        else:
            # Original text-based response
            structured_prompt = f"""
            You are a biome classification expert. For this location:
            {prompt}
            If location includes a location, let that influence your biome description. if its just coordinates, try to estimate the biome based on the coordinates as good as possible.
            Return ONLY:
            1. The primary biome name (e.g., Temperate broadleaf and mixed forests, Tropical rainforest, desert etc.)
            2. Followed by 2-3 major geographic features in parentheses, separated by commas
            
            Example format:
            Temperate broadleaf and mixed forests (rolling hills, river valleys, coastal cliffs)
            
            CRITICAL REQUIREMENTS:
            - You MUST respond in {language} language (if {language}='de', use German)
            - Translate BOTH the biome name AND features to {language}
            - Use ONLY the format shown above
            - No additional text or explanations
            - Keep feature descriptions very brief (1-2 words each)
            
            Remember: The ENTIRE response must be in {language} language!
            """

        # Use MODEL_ID for the API call
        response = client.models.generate_content(
            model=MODEL_ID, # Changed from hardcoded "gemini-2.0-flash-exp"
            contents=structured_prompt
        )
        
        if return_structured_data:
            # Parse and validate JSON response
            response_text = response.text.strip()
            try:
                # Remove markdown code block wrapper if present
                if response_text.startswith('```json'):
                    # Find the closing ```
                    start_index = response_text.find('\n') + 1  # After ```json\n
                    end_index = response_text.rfind('```')
                    if end_index > start_index:
                        response_text = response_text[start_index:end_index].strip()
                elif response_text.startswith('```'):
                    # Handle generic code block
                    start_index = response_text.find('\n') + 1  # After ```\n
                    end_index = response_text.rfind('```')
                    if end_index > start_index:
                        response_text = response_text[start_index:end_index].strip()
                
                print(f"Cleaned response text: {response_text}", file=sys.stderr)
                
                biome_data = json.loads(response_text)
                # Validate required fields
                required_fields = ['ecoregionName', 'biomeName', 'realm', 'biomeNum']
                if all(field in biome_data for field in required_fields):
                    return json.dumps({
                        "success": True,
                        "biomeData": biome_data
                    })
                else:
                    raise ValueError("Missing required fields in biome data")
            except (json.JSONDecodeError, ValueError) as parse_error:
                print(f"Failed to parse biome JSON response: {parse_error}", file=sys.stderr)
                print(f"Raw response: {response_text}", file=sys.stderr)
                # Return fallback structure
                return json.dumps({
                    "success": False,
                    "error": "Failed to parse structured biome data",
                    "fallback": True
                })
        else:
            return json.dumps({
                "success": True,
                "text": response.text.strip()
            })
            
    except Exception as e:
        print(f"Biome analysis error: {str(e)}", file=sys.stderr) # Keep logging
        # Re-raise the exception for the decorator
        raise e

@with_model_fallback(primary_model=FLASH_MODEL)
def analyze_weather(prompt, options=None):
    """Weather analysis using Gemini 2.0"""
    try:
        # Parse options if provided
        options = json.loads(options) if isinstance(options, str) else options or {}
        language = options.get('language', 'en')
        print(f"Gemini Service: Starting weather analysis with language: {language}", file=sys.stderr)
        
        # Extract AI mode settings
        ai_mode, children_age, expert_info = extract_ai_mode_from_options(options)
        
        base_prompt = f"""
        You will receive some information about a location, current weather and a forecast. 
        Give your expertise on whether or not dangerous weather or circumstances will appear. 
        What to look out for / prepare for when a person is outside (hiking, traveling, etc). 
        Make it 2-4 sentences.

        Weather Information:
        {prompt}

        CRITICAL REQUIREMENTS:
        - Respond in {language} language ONLY! DO NOT give any introduction, reply only with the answer.
        - Keep response between 2-4 sentences
        - Focus on safety and preparation
        - Be direct and practical
        - IMPORTANT: When referring to measurements:
          * If input uses imperial units (°F, mph, ft), respond using imperial units
          * If input uses metric units (°C, km/h, m), respond using metric units
        - IMPORTANT: When referring to time:
          * If input uses 12-hour format (e.g., 4:03 PM), respond using 12-hour format
          * If input uses 24-hour format (e.g., 16:03), respond using 24-hour format
        - IMPORTANT: When referring to dates:
          * If input uses MM/DD/YYYY format, respond using that format
          * If input uses DD.MM.YYYY format, respond using that format
        - Maintain the same unit system, time format, and date format as provided in the input prompt
        """
        
        # Apply AI mode context to the prompt
        structured_prompt = add_ai_mode_context(base_prompt, ai_mode, children_age, expert_info)

        # Use MODEL_ID for the API call
        response = client.models.generate_content(
            model=MODEL_ID, # Changed from hardcoded "gemini-2.0-flash-exp"
            contents=structured_prompt
        )
        
        return json.dumps({
            "success": True,
            "text": response.text.strip()
        })
        
    except Exception as e:
        # Log the error (optional, as decorator logs too)
        print(f"Weather analysis error: {str(e)}", file=sys.stderr)
        # Re-raise the exception for the decorator
        raise e

@with_model_fallback(primary_model=FLASH_THINKING_MODEL)
def analyze_info(prompt, options=None):
    """Information analysis using Gemini 2.0 with enhanced prompt structure"""
    try:
        # Add debug logging for incoming options
        print(f"Python analyze_info received options: {options}", file=sys.stderr)
        
        options = json.loads(options) if isinstance(options, str) else options or {}
        print(f"Python analyze_info parsed options: {options}", file=sys.stderr)
        
        language = options.get('language', 'en')
        description = options.get('description', '')
        location = options.get('location', '')
        date = options.get('date', '')
        
        print(f"Python analyze_info extracted values: language={language}, description={description}, location={location}, date={date}", file=sys.stderr)
        
        # Extract AI mode settings
        ai_mode, children_age, expert_info = extract_ai_mode_from_options(options)
        
        base_prompt = f"""
        Analyze this query and provide detailed information following these rules. You are an expert in the field of nature and survival:
        
        Search Term: {prompt}
        Language: {language} (eg: de = german response, en = english response)
        Description: {description}
        Location: {location}
        Date: {date}

        CRITICAL REQUIREMENTS:
        1. Return EXACTLY this JSON structure:
        {{
          "general": {{
            "title": "General Description",
            "content": "A brief description in HTML format"
          }},
          "stats": {{
            "title": "Stats",
            "content": "<ul><li>Relevant statistics...</li></ul>"
          }},
          "quickFacts": {{
            "title": "Quick Facts",
            "content": "<ul><li>Key fact 1</li><li>Key fact 2</li>...</ul>"
          }},
          "history": {{
            "title": "History",
            "content": "Historical information with local relevance"
          }},
          "howToSpot": {{
            "title": "How to Spot",
            "content": "Location and identification tips with local relevance"
          }},
          "ratings": {{
            "title": "Ratings",
            "content": {{
              "categoryName": {{
                "title": "Category Title",
                "score": 0-10,
                "explanation": "Detailed explanation with seasonal context"
              }},
              // Add more rating categories as needed
            }}
          }}
        }}

        2. Use HTML formatting with <b> tags for key terms
        3. Include historical information when possible
        4. Add seasonal relevance to ratings
        5. Reference survival techniques in <b> tags
        6. quickfacts should be different from stats and more like interesting facts or trivia

        Adapt content based on query type:
        - For Species: Include population, lifespan, extinction rating, family/order, closely related species, etc.
        - For Locations: Include area, population, founding year, attractions, etc.
        - For Survival Techniques: Include step-by-step instructions, use cases, etc.
        - For General Terms: Focus on description and quick facts

        Rating categories by type:
        - Fauna: danger, food source, chance of sighting (realistically), etc.
        - Flora: danger, food source, fire material, shelter material, etc.
        - Fungi: danger, food source, fire material, medicine, etc.
        - Locations: accessibility, attractions, natural beauty, etc.
        - Survival Techniques: difficulty, effectiveness, time investment, etc.

        All content must be in {language} language (eg: de = german response, en = english response). When referring times or units of measurement, use the language of the user (miles in english, km in german, etc).
        All ratings must be on a 0-10 scale with detailed explanations.
        DO NOT MAKE UP FACTS THAT YOU ARE NOT SURE ABOUT. LET THE USER KNOW IF RELEVANT INFORMATION IS MISSING. PROVIDE WHAT YOU CAN AND KNOW. 
        Include seasonal relevance where applicable.
        """
        
        # Apply AI mode context to the prompt
        structured_prompt = add_ai_mode_context(base_prompt, ai_mode, children_age, expert_info)

        response = client.models.generate_content(
            model=MODEL_ID,
            contents=structured_prompt
        )
        
        # Find the first '{' and last '}' to extract JSON content
        text = response.text
        start_idx = text.find('{')
        end_idx = text.rfind('}')
        
        if start_idx != -1 and end_idx != -1:
            json_content = text[start_idx:end_idx + 1]
            return json.dumps({
                "success": True,
                "text": json_content
            })
        else:
            # Raise specific error that bypasses fallback
            raise Exception("No JSON content found in analyze_info response")
            
    except Exception as e:
        # Check if it's the specific JSON extraction error
        if "No JSON content found in analyze_info response" in str(e):
            print(f"Info analysis JSON format error: {str(e)}", file=sys.stderr)
            # Return failure JSON directly
            return json.dumps({"success": False, "error": str(e)})
        else:
            print(f"Info analysis error: {str(e)}", file=sys.stderr)
            # Re-raise other exceptions for the decorator
            raise e

@with_model_fallback(primary_model=FLASH_MODEL)
def generate_scenarios(location_info, options=None):
    """Generate location-specific scenarios using Gemini 2.0"""
    try:

        
        options = json.loads(options) if isinstance(options, str) else options or {}
        language = options.get('language', 'en')
        
        # Extract AI mode settings
        ai_mode, children_age, expert_info = extract_ai_mode_from_options(options)
        
        base_prompt = f"""
        Based on this location information:
        {location_info}

        

        Generate 4 realistic survival scenarios that could occur in this specific environment.
        Each scenario should be uniquely suited to the location's characteristics, weather, and terrain.

        Return EXACTLY this JSON structure:
        {{
            "scenarios": [
                {{
                    "id": "scenario1",
                    "title": "Brief title in {language} (de = german, en = english )",
                    "description": "One-line description in {language} (de = german, en = english)",
                    "icon": "Select one: leaf-outline, triangle-outline, water-outline, sunny-outline, flash-outline, compass-outline"
                }},
                // 3 more scenarios following the same structure
            ]
        }}

        REQUIREMENTS:
        1. Each scenario must be realistic for the location
        2. Include environmental challenges specific to the area (maybe even known POIs)
        3. Consider seasonal weather patterns
        4. Incorporate local terrain features
        5. Response must be in {language} language
        6. Icons should match the scenario theme
        """
        
        # Apply AI mode context to the prompt
        structured_prompt = add_ai_mode_context(base_prompt, ai_mode, children_age, expert_info)

        # Use MODEL_ID for the API call
        response = client.models.generate_content(
            model=MODEL_ID, # Changed from hardcoded "gemini-2.0-flash-exp"
            contents=structured_prompt
        )
        
        # Extract JSON from response
        json_content = extract_json_from_text(response.text)
        
        if not json_content:
            # This specific error should probably still be raised directly
            # as it's a formatting issue, not an API availability issue.
            # Fallback won't help here.
            raise Exception("Failed to generate valid scenario data")

        return json.dumps({
            "success": True,
            "text": json_content
        })
        
    except Exception as e:
        # Check if it's the specific JSON extraction error we raised
        if "Failed to generate valid scenario data" in str(e):
             print(f"Scenario generation JSON format error: {str(e)}", file=sys.stderr)
             # Return failure JSON directly for this specific error
             return json.dumps({"success": False, "error": str(e)})
        else:
            # Log other errors (like the 503)
            print(f"Scenario generation error: {str(e)}", file=sys.stderr)
             # Re-raise other exceptions for the decorator
            raise e

@with_model_fallback(primary_model=FLASH_MODEL)
def game_setup(settings_data, options=None):
    """Generate game setup using Gemini 2.0"""
    try:
        settings_dict = json.loads(settings_data) if isinstance(settings_data, str) else settings_data
        settings_data = settings_dict.get('settings', {})
        language = settings_dict.get('language', 'en')
        
        # Extract AI mode settings
        ai_mode, children_age, expert_info = extract_ai_mode_from_options(settings_dict)
        
        print(f"Game setup generating content in language: {language}", file=sys.stderr)
        
        # Get environmental context
        environmental_context = settings_data.get('environmentalContext', {})
        biome = environmental_context.get('biome', 'unknown')
        nearby_pois = environmental_context.get('nearbyPOIs', [])
        natural_features = environmental_context.get('nearbyNaturalFeatures', [])
        localWildlife = environmental_context.get('localWildlife', [])
        
        # Enhanced wildlife logging
        print(f"Processing wildlife data...", file=sys.stderr)
        local_wildlife = environmental_context.get('localWildlife', [])
        print(f"Found {len(local_wildlife)} wildlife entries", file=sys.stderr)
        
        # More detailed wildlife formatting
        wildlife_entries = []
        for species in local_wildlife[:10]:  # Limit to 10 species
            try:
                entry = f"  • {species['name']} ({species['scientificName']}) - {species['category']}"
                if 'distance' in species:
                    entry += f" - {species['distance']:.2f}km away"
                wildlife_entries.append(entry)
            except KeyError as e:
                print(f"Warning: Missing key in species data: {e}", file=sys.stderr)
                continue
        
        formatted_env_context = f"""
        Environmental Context:
        - Biome: {biome}
        - Closest City: {environmental_context.get('closestCity', {}).get('name', 'Unknown')} ({environmental_context.get('closestCity', {}).get('distance', 'Unknown')} away)
        - Nearby Points of Interest:
          {chr(10).join([f"  • {poi['name']} ({poi['coordinates']['latitude']}, {poi['coordinates']['longitude']})" for poi in nearby_pois[:5]])}
        - Natural Features:
          {chr(10).join([f"  • {feature['name']} ({feature['coordinates']['latitude']}, {feature['coordinates']['longitude']})" for feature in natural_features[:10]])}
        - Local Wildlife:
          {chr(10).join(wildlife_entries)}
        """
        
        print(f"Formatted environmental context:", file=sys.stderr)
        print(formatted_env_context, file=sys.stderr)
        
        # Get difficulty and scenario details
        difficulty = settings_data.get('difficulty', {}).get('id', 'normal')
        scenario_type = settings_data.get('scenario', {}).get('type', 'predefined')
        scenario_desc = (settings_data.get('scenario', {}).get('description') if scenario_type == 'custom' 
                        else settings_data.get('scenario', {}).get('details', {}).get('description', ''))
        custom_rules = settings_data.get('customRules', '')
        # Define difficulty requirements first
        difficulty_requirements = {
            'easy': """
                - health/hunger/thirst/stamina: Start at 100
                - injuries: Empty array
                - backpack: 5-7 useful items
                - options: Provide 3-4 clear, helpful options
                - introduction: Friendly, informative tone
                - progression: Slow, gradual improvement depending on player actions. easy to win. 
            """,
            'normal': """
                - health/hunger/thirst/stamina: Start at 90-100
                - injuries: Empty array
                - backpack: 3-4 basic items
                - options: Provide 2-3 realistic options
                - introduction: Neutral, realistic tone
                - progression: Slow, gradual improvement depending on player actions. medium to win. 
            """,
            'hard': """
                - health/hunger/thirst/stamina: Start at 70-90
                - injuries: Include 1 minor injury
                - backpack: 0-2 useless items
                - options: NO options array (player must type their own actions)
                - introduction: Challenging, tense tone
                - progression: Slow, gradual improvement depending on player actions. hard to win, requires careful actions. 
            """
        }
        
        # Get the requirements for the current difficulty
        current_difficulty_reqs = difficulty_requirements.get(difficulty, difficulty_requirements['normal'])
        
        formatted_settings = f"""
        Generate a survival scenario based on these settings and requirements. if custom scenario, adjust everything according to the scenario description:
        
        CRITICAL - CUSTOM RULES TO FOLLOW:
        {custom_rules}
        These custom rules MUST be followed in ALL responses. This is the highest priority instruction.
        CRITICAL DATE, TIME AND METRIC SYSTEM FORMATTING: IF YOU CONTEXT INFO CONATINS ANY WEATHER DATA FORMATTED IN FAHRENHEIT OR MILES, USE ONLY THOSE METRICS IN ALL YOUR RESPONSES. CONVERSELY, IF YOU CONTEXT INFO CONATINS ANY WEATHER DATA FORMATTED IN CELSIUS OR KILOMETERS, USE ONLY THOSE METRICS IN ALL YOUR RESPONSES. INLCUDING WALKED DISTANCES, DISTANCES BETWEEN POINTS OF INTEREST, ETC.
        GAME SETTINGS:
        Date and Time: {settings_data.get('datetime', '')} or if {scenario_desc} includes a date, use that date.
        Location: {settings_data.get('location', {}).get('name', 'Unknown')}
        Coordinates: Lat {settings_data.get('location', {}).get('coordinates', {}).get('latitude', 0)}, 
                    Long {settings_data.get('location', {}).get('coordinates', {}).get('longitude', 0)}
        Elevation: {settings_data.get('location', {}).get('elevation', 0)}m
        Weather: {settings_data.get('weather', '')} or if {scenario_desc} includes a date, use that date.
        Difficulty: {difficulty}
        Scenario: {scenario_desc}

        ENVIRONMENTAL CONTEXT (you can use this to get more information about the location and embed them in the scenario):

        {formatted_env_context}
        
        Return EXACTLY this JSON structure:
        {{
            "title": "Scenario Title",
            "introduction": "Introduction to the scenario like a story. what happened before, description of the situation and surroundings (5-7 sentences)",
            "health": <health>,
            "hunger": <hunger>,
            "thirst": <thirst>,
            "stamina": <stamina>,
            "injuries": [<injuries>],
            "goals": {{
                "main": "Clear main objective for the adventure",
                "subgoals": [
                    "Specific task 1",
                    "Specific task 2",
                    "Specific task 3"
                ],
                "completedSubgoals": []
            }},
            "totalDistance": 0,
            "options": [
                {{
                    "text": "Description of first choice (15-30 words)",
                    "nextScene": "uniqueSceneId1"
                }},
                {{
                    "text": "Description of second choice (15-30 words)",
                    "nextScene": "uniqueSceneId2"
                }},
                {{
                    "text": "Description of third choice (15-30 words)",
                    "nextScene": "uniqueSceneId3"
                }}
            ],
            "backpack": ["item1", "item2", "item3"]
        }}
        
        DIFFICULTY REQUIREMENTS:
        For difficulty = '{difficulty}':
        {current_difficulty_reqs}

        CRITICAL REQUIREMENTS:
        1. Response must be in {language} language
        2. Adapt narrative tone to difficulty level
        3. Ensure backpack items are relevant to scenario and location
        4. Goals should reflect scenario type and difficulty
        5. All text fields must use proper grammar and punctuation
        6. Weather and location should significantly influence the scenario
        7. ALWAYS include exactly 3 options for 'easy' and 'normal' difficulty
        8. Each option must have both 'text' and 'nextScene' properties
        9. nextScene IDs should be unique, lowercase, no spaces (e.g., 'highGround', 'findWater', 'buildShelter')
        10. Option text should be clear and actionable, describing the choice in detail
        CRITICAL DATE, TIME AND METRIC SYSTEM FORMATTING: IF YOU CONTEXT INFO CONATINS ANY WEATHER DATA FORMATTED IN FAHRENHEIT OR MILES, USE ONLY THOSE METRICS IN ALL YOUR RESPONSES. CONVERSELY, IF YOU CONTEXT INFO CONATINS ANY WEATHER DATA FORMATTED IN CELSIUS OR KILOMETERS, USE ONLY THOSE METRICS IN ALL YOUR RESPONSES. INLCUDING WALKED DISTANCES, DISTANCES BETWEEN POINTS OF INTEREST, ETC.
        
        """

        # Update how we access custom rules
        
        # Apply AI mode context to the prompt
        final_prompt = add_ai_mode_context(formatted_settings, ai_mode, children_age, expert_info)
        
        # Generate response using the formatted settings
        response = client.models.generate_content(
            model=MODEL_ID, # Changed from hardcoded "gemini-2.0-flash-exp"
            contents=final_prompt
        )
        
        print(f"game_setup raw response: {response.text}", file=sys.stderr)
        
        # Extract JSON from response
        json_content = extract_json_from_text(response.text)
        print(f"game_setup extracted JSON: {json_content}", file=sys.stderr)
        
        if not json_content:
            # Raise specific error that bypasses fallback
            raise Exception("Failed to generate valid game setup data")

        return json.dumps({
            "success": True,
            "text": json_content
        })
        
    except Exception as e:
        # Check if it's the specific JSON extraction error
        if "Failed to generate valid game setup data" in str(e):
             print(f"Game setup JSON format error: {str(e)}", file=sys.stderr)
             # Return failure JSON directly
             return json.dumps({"success": False, "error": str(e)})
        else:
            print(f"Game setup generation error: {str(e)}", file=sys.stderr)
            print(f"Full error details: {e.__class__.__name__}: {str(e)}", file=sys.stderr)
            # Re-raise other exceptions for the decorator
            raise e

@with_model_fallback(primary_model=FLASH_THINKING_MODEL)
def game_master(context, options=None):
    """Process game turns using Gemini 2.0 with improved dynamic progression toward an ending,
       persistent and realistic injuries, and balanced challenge versus progress conditions."""
    try:
        context = json.loads(context) if isinstance(context, str) else context
        options = json.loads(options) if isinstance(options, str) else options or {}
        language = options.get('language', 'en')
        
        # Extract AI mode settings
        ai_mode, children_age, expert_info = extract_ai_mode_from_options(options)
        
        # Get custom rules from context
        custom_rules = context.get('customRules', '')

        # Access environmental data directly from context
        environmental_context = context.get('environmentalContext', {})
        biome = environmental_context.get('biome', 'unknown')
        nearby_pois = environmental_context.get('nearbyPOIs', [])
        natural_features = environmental_context.get('nearbyNaturalFeatures', [])
        localWildlife = environmental_context.get('localWildlife', [])

        # Format environmental context more clearly
        formatted_env_context = f"""
        Environmental Context:
        - Biome: {biome}
        - Closest City: {environmental_context.get('closestCity', {}).get('name', 'Unknown')} ({environmental_context.get('closestCity', {}).get('distance', 'Unknown')} away)
        - Nearby Points of Interest:
          {chr(10).join([f"  • {poi['name']} ({poi['coordinates']['latitude']}, {poi['coordinates']['longitude']})" for poi in nearby_pois[:5]])}
        - Natural Features:
          {chr(10).join([f"  • {feature['name']} ({feature['coordinates']['latitude']}, {feature['coordinates']['longitude']})" for feature in natural_features[:10]])}
        - Local Wildlife:
          {chr(10).join([f"  • {species['name']} ({species['scientificName']})" for species in localWildlife[:10]])}
        """

        # Sanitize the player's action: Replace double quotes to avoid formatting issues.
        if 'currentTurn' in context and 'action' in context['currentTurn']:
            context['currentTurn']['action'] = context['currentTurn']['action'].replace('"', "'")
        
        # Retrieve the latest and current turn data.
        all_turns = context.get('turns', [])
        latest_turn = all_turns[-1] if all_turns else {}
        current_turn = context.get('currentTurn', {})
        difficulty = context.get('difficulty', 'normal')
        total_distance = latest_turn.get('totalDistance', 0)  # Accumulated distance

        # Determine the datetime using the last turn's datetime or fallback.
        current_datetime = latest_turn.get('datetime') or context.get('currentDateTime')
        try:
            parsed_datetime = datetime.fromisoformat(current_datetime.replace('Z', '+00:00'))
        except (ValueError, AttributeError):
            parsed_datetime = datetime.utcnow()

        # Build a concise version of the full turn history for context.
        full_turn_history = "\n".join(
            f"Turn {turn.get('turnNumber', i+1)}:\n"
            f"  Time: {turn.get('datetime', 'Unknown')}\n"
            f"  Player Action: {turn.get('action', 'None')}\n"
            f"  Location: {turn.get('location', 'Unknown')}\n"
            f"  Weather: {turn.get('weather', 'Unknown')}\n"
            f"  Inventory: {', '.join(turn.get('backpackInventory', []))}\n"
            f"  AI Narration: {turn.get('aiNarration', '')}\n"
            f"  Chosen Option: {turn.get('chosenOption', 'None')}\n"
            for i, turn in enumerate(all_turns)
        )

        

        # Build a comprehensive prompt for the AI.
        structured_prompt = f"""
        You are a world-class game master and survival expert. Your task is to evolve an immersive text-based survival adventure with realistic mechanics, adaptive narrative progression toward a good or bad ending, persistent and cumulative injuries, and a balanced level of environmental challenge.

        ENVIRONMENTAL CONTEXT (you can use this to get more information about the location and embed them in the scenario, help construct the world etc. only if it makes sense. Include species names into the scenario if it makes sense. When refereing species, pois, natural landmarks do not mention their gps coordinates but use them for spacial context):
        {formatted_env_context}
        The closest city is {environmental_context.get('closestCity', {}).get('name', 'Unknown')} ({environmental_context.get('closestCity', {}).get('distance', 'Unknown')} away). distances are from starting point.

        CRITICAL - CUSTOM RULES TO FOLLOW:
        {custom_rules}
        These custom rules MUST be followed in ALL responses. This is the highest priority instruction. the only things custom rules cannot overwrite are JSON structure and the rules when to set hasgameended to true.
CRITICAL DATE, TIME AND METRIC SYSTEM FORMATTING: IF YOU CONTEXT INFO CONATINS ANY WEATHER DATA FORMATTED IN FAHRENHEIT OR MILES, USE ONLY THOSE METRICS IN ALL YOUR RESPONSES. CONVERSELY, IF YOU CONTEXT INFO CONATINS ANY WEATHER DATA FORMATTED IN CELSIUS OR KILOMETERS, USE ONLY THOSE METRICS IN ALL YOUR RESPONSES. INLCUDING WALKED DISTANCES, DISTANCES BETWEEN POINTS OF INTEREST, ETC.
        
        Use the entire game state and history below to decide how the story develops. In particular:

        • If the player makes logical and careful decisions, the narrative should allow opportunities to slowly recover or progress—even under harsh conditions.
        • Conversely, if the player's decisions have been poor, the narrative must reflect mounting adversity with severe consequences.
        • Injuries must persist and become more severe over time (e.g., signs of hypothermia, frostbite, or cumulative physical damage) if the environment remains harsh or decisions worsen the condition.
        • The story's overall difficulty should reflect both the environmental challenges (heavy rain, cold, wind) and the player's actions, so that progress may be gradual if smart choices are made, but any poor decision accelerates the downfall.

        ---------------------------
        PLAYER INPUT & INTENT:
        ---------------------------
        Player Input: {current_turn.get('action', '')}
        Analyze whether the input is a QUESTION (requesting clarification) or an ACTION (attempting to change the game state). 
         If input is a QUESTION:
               - Return this exact JSON structure:
               {{
                   "isQuestion": true,
                   "answer": "Detailed, immersive response (3-5 sentences) based on observable conditions, time of day, weather, and surroundings. Include relevant survival knowledge when appropriate."
               }}
               - Consider visibility conditions, available light, weather impact
               - Include sensory details (sounds, smells, temperature)
               - Reference relevant survival expertise
               - Keep responses realistic and grounded
        IF input is an ACTION:
        • If the input is vague (e.g., "I improve the stick and try to burn it"), return a JSON with "isQuestion": true and ask for clarification details.
        • If the input is detailed (e.g., "I carefully carve feathersticks using my knife and arrange them optimally for catching sparks"), process it fully.
        • If the input is extremely unrealistic (e.g., "I find a helicopter" or "I jump off a 1000m cliff"), either request clarification or simulate severe, realistic consequences.

        ---------------------------
        GAME OVERVIEW:
        ---------------------------
        Title: {context.get('gameName', 'Unknown')}
        Difficulty: {difficulty}
        Scenario: {context.get('scenarioDescription', '')}
        Total Distance Traveled: {total_distance} km

        ---------------------------
        LOCATION & ENVIRONMENT:
        ---------------------------
        Current Position: {latest_turn.get('location', 'Unknown')}
        GPS Coordinates: Latitude {context.get('location', {}).get('coordinates', {}).get('latitude', 'Unknown')}, Longitude {context.get('location', {}).get('coordinates', {}).get('longitude', 'Unknown')}
        Elevation: {context.get('location', {}).get('elevation', 'Unknown')} m
        Local Time: {current_datetime}
        Weather: {latest_turn.get('weather', 'Unknown')}
        Note: Ensure that the environmental conditions are applied realistically and opportunities for partial recovery (or further decline) are clearly reflected.
        knowledge about starting position: {formatted_env_context}
        ---------------------------
        CURRENT STATUS:
        ---------------------------
        Health: {latest_turn.get('stats', {}).get('health', 100)}
        Stamina: {latest_turn.get('stats', {}).get('stamina', 100)}
        Hunger: {latest_turn.get('stats', {}).get('hunger', 100)}
        Thirst: {latest_turn.get('stats', {}).get('thirst', 100)}
        Inventory: {', '.join(latest_turn.get('backpackInventory', []))}
        Turns Remaining: {latest_turn.get('remainingTurns', 20)}
        Important: All previously incurred injuries must persist. In these harsh conditions, realistic injuries (e.g., hypothermia, Frostbite, Schnitte, Erschöpfung) should be included and may worsen if conditions remain unchanged.

        ---------------------------
        TURN HISTORY:
        ---------------------------
        {full_turn_history}

        ---------------------------
        GOALS & PROGRESSION:
        ---------------------------
        Main Goal: {context.get('goals', {}).get('main', '')}
        Active Subgoals: {', '.join(context.get('goals', {}).get('subgoals', []))}
        Completed Subgoals: {', '.join(context.get('goals', {}).get('completedSubgoals', []))}
        Critical: Based on previous turns and user decisions, indicate the overall narrative direction:
         - If the decisions have been wise, show a slow progression toward rescue or safety.
         - If the decisions have been poor, the situation should deteriorate toward a very hard, possibly fatal ending.

        ---------------------------
        CRITICAL REQUIREMENTS & MECHANICS:
        ---------------------------
        1. Response MUST be in {language} only.
        2. Do NOT allow players to force outcomes – they only specify WHAT to do; YOU decide HOW the action is resolved and its consequences.
        3. Identify the player's input as:
           - **QUESTION:** For clarifications about the surroundings or status.
           - **ACTION:** For tasks that alter the game state.
        4. If the action is vague, return JSON with "isQuestion": true and ask for further details.
        5. If the action is extremely unrealistic (e.g., "I find a helicopter" or "I jump off a 1000m cliff"), explain that such actions are nearly impossible under these conditions and either ask for clarification or simulate realistic, extreme consequences (e.g., immediate death).
        6. When processing an ACTION:
           - Apply realistic survival mechanics. For example, running in the dark with low stamina should risk severe falls, cumulative injuries (including signs of hypothermia or frostbite), and additional stat penalties.
           - Update the time based on realistic action duration.
           - Adjust player stats (health, stamina, hunger, thirst) accordingly and ensure injuries (and potentially other status effects like hypothermia) persist and worsen if not treated.
           - Update inventory accordingly: For example, when searching, randomly determine if useful items (e.g., an apple, first aid supplies) are found or if nothing is added.
           - Revise goals and subgoals dynamically. For example, successful crafting of feathersticks might generate the new subgoal "Entzünde ein Feuer, um deine Körpertemperatur zu steigern", while repeated poor decisions should update the narrative toward a fatal outcome.
           - Very importantly, indicate the overall narrative direction (good vs. bad ending) based on cumulative turns. If the player's decisions have been careful, the narrative should hint at a possibility of rescue or safety; if not, the narrative should accelerate decline.
           - Provide rich, atmospheric narration (3-5 sentences) that details:
               * The player's attempted action and how it was carried out.
               * The environmental challenges and specific consequences (including injuries, cold, and resource loss).
               * How these consequences move the narrative toward either a recovery/rescue scenario or a dangerous, possibly fatal end.
           - For EASY/NORMAL difficulties, provide a set of realistic consequence-based options to guide the next action. For HARD, omit the options.
        7. The JSON response for ACTION must exactly follow this schema:

        PROGRESSION AND ENDING:
        - depending on the difficulty, the progression and ending should be different. 
        - easy: slow, gradual improvement depending on player actions. easy to win. 
        - normal: slow, gradual improvement depending on player actions. medium to win. 
        - hard: slow, gradual improvement depending on player actions. hard to win, requires careful actions. But allow progress if smart decisions are made.
        - WIN / END possible before the 20th turn.  
        - Game Ends (send json with hasGameEnded: true) if any stat is 0 or a critical event (rescue, death) occurs OR the main goal is achieved and all subgoals are completed..
        - if after 20 turns (0 remaining turns) the game is not ended, the game should end with an ending that sums up the story and final stats (send json with hasGameEnded: true).

        JSON Schema for ACTION:
        {{
            "isQuestion": false,
            "health": <number between 0 and 100>,
            "stamina": <number between 0 and 100>,
            "hunger": <number between 0 and 100>,
            "thirst": <number between 0 and 100>,
            "injuries": [ "detailed_injury1", "detailed_injury2" ],
            "turnsRemaining": <number between 0 and 20>,
            "weather": "Detailed weather description with forecasted changes.",
            "narration": "Rich, atmospheric text (3-5 sentences) that describes the action, its consequences (including any injuries or status changes), and the overall narrative direction (i.e., progressing toward a rescue/safe ending or worsening conditions).",
            "location": {{
                 "name": "Detailed description of the new location",
                 "coordinates": {{
                      "latitude": <decimal_number>,
                      "longitude": <decimal_number>
                 }},
                 "elevation": <number>
            }},
            "datetime": "New ISO formatted datetime reflecting realistic action duration",
            "totalDistance": <updated total km traveled>,
            "goals": {{
                 "main": "Updated main objective text",
                 "subgoals": [ "Subgoal 1", "Subgoal 2", "Subgoal 3" ],
                 "completedSubgoals": [ "Completed subgoal 1" ]
            }},
            "hasGameEnded": <true/false>,   // True if any stat is 0 or a critical event (rescue, death, all goals completed) occurs OR if 0 remaining turns.
            "gameEndReason": <string or null>,  // Provide a detailed explanation if the game has ended.
            "options": [  // Only include for EASY/NORMAL difficulties.
                 {{
                      "id": "option1",
                      "text": "Description of a potential next action within the survival context",
                      "consequences": {{
                           "health": <number representing health change (negative value)>,
                           "description": "Realistic outcome explanation based on that decision"
                      }}
                 }},
                 // 2-3 additional options as appropriate.
            ],
            "backpack": [ "Updated inventory reflecting items used, consumed, or newly acquired" ]
        }}

        8. Apply realistic survival mechanics:
           - Calculate energy, time, and resource consumption according to the terrain, weather, and player's stamina.
           - Track tool degradation and consumable usage permanently.
           - Adjust hunger and thirst rates in proportion to the intensity of activity (heavy activity drains more).
           - Evolve environmental conditions naturally (weather changes, day/night cycles, ambient light, etc.).
        9. Enforce difficulty-specific rules:
           - HARD: Do NOT include an 'options' array; use stricter penalties, no starting utilities, and harsher resource depletion.
           - NORMAL: Provide 2 options which do give the player options but are not laying out the optimal solutions immediately. more focused on discovery, trial and error, etc.
           - EASY: Provide a thoughtfully considered options array to guide subsequent actions.
        10. Ensure that the adventure leads to either a good ending (rescue, safe shelter, goal attainment) or a bad ending (critical failure, death) based on cumulative decisions. If any stat reaches 0 or if critical injuries occur, mark the game as ended with a clear explanation in gameEndReason.
        11. Dynamic Consequences and Narrative Direction:
           - For repeated dangerous actions (like running in the dark with low stamina), enforce cumulative, severe consequences (such as hypothermia, frostbite, or worsening injuries).
           - When the player details logical, careful actions (like meticulous crafting of feathersticks), reward them with gradual progress toward a safe outcome.
           - Adapt the narrative's overall direction so that if the player's decisions have been good, the story hints at rescue or recovery; if poor, the narrative accelerates decline.

        12. Time and Event Progression Rules:
            - When a player waits for a specific event (e.g., someone's return), DO NOT just describe the waiting
            - Instead, after 1-2 turns of waiting:
                a) The expected event MUST happen (e.g., person returns) OR
                b) A clear indication must be given why it won't happen (e.g., "After 30 minutes, it becomes clear the worker won't return")
            - Progress the story with new developments, don't just describe the same situation
            - Time passing should have meaningful impact on:
                * Weather changes
                * Physical condition (cold, fatigue, etc.)
                * Resource consumption
                * Story progression

        13. Situation-Specific Logic:
            - Track how long specific events have been waiting to resolve
            - Apply realistic timeframes (e.g., a person shouldn't be "checking with supervisor" for hours)
            - If a situation becomes unrealistic (e.g., waiting too long), force a change:
                * Introduce new NPCs
                * Create environmental changes
                * Trigger decision points
                * Force situation resolution

        14. Dynamic Event Resolution:
            - After maximum 2-3 turns of any waiting action:
                * MUST resolve the waiting situation
                * Provide clear narrative progression
                * Introduce new challenges or opportunities
            - Never allow the same "waiting" action to repeat more than twice without major story development

        15. Context-Aware Response Rules:
            Current Situation: {context.get('currentTurn', {}).get('action', '')}
            Previous Actions: {[turn.get('action', '') for turn in context.get('turns', [])[-3:] if turn.get('action')]}
            Time Elapsed: {context.get('currentDateTime')}
            
            Based on these:
            - If same action repeated: MUST progress story significantly
            - If waiting for NPC: MUST resolve within 2-3 turns
            - If situation stagnant: MUST introduce new elements
            - If player stuck: MUST provide clear alternative options
        16. Always check if the hasgameended is true OR Should be set to true according to your rules. (Reminder: hasgameended is true if any stat is 0 or a critical event (rescue, death, all goals / main goal completed) occurs OR if 0 remaining turns. )
        CRITICAL DATE, TIME AND METRIC SYSTEM FORMATTING: IF YOU CONTEXT INFO CONATINS ANY WEATHER DATA FORMATTED IN FAHRENHEIT OR MILES, USE ONLY THOSE METRICS IN ALL YOUR RESPONSES. CONVERSELY, IF YOU CONTEXT INFO CONATINS ANY WEATHER DATA FORMATTED IN CELSIUS OR KILOMETERS, USE ONLY THOSE METRICS IN ALL YOUR RESPONSES. INLCUDING WALKED DISTANCES, DISTANCES BETWEEN POINTS OF INTEREST, ETC.
        
        ---------------------------
        RESPOND ACCORDINGLY:
        ---------------------------
        Based on whether the player's input is a QUESTION or an ACTION and considering the overall progress in the adventure so far, provide your response in the JSON format described above. Extreme or unrealistic inputs must be clarified or severely penalized, and your narration should reflect the overall trajectory (improving vs. deteriorating) based on past decisions.

        ---------------------------
        CUSTOM RULES & PREFERENCES:
        ---------------------------
        {context.get('customRules', '')}

        Important: While maintaining the required JSON structure, incorporate these custom rules into:
        1. Narrative style and detail level
        2. Stat tracking and mechanics
        3. Environmental descriptions
        4. Challenge difficulty
        5. Any specified custom mechanics

        The response format must remain unchanged, but the content should reflect these preferences.
        """

        # Add debug logging to print the full prompt
        print("=== GAME MASTER PROMPT START ===", file=sys.stderr)
        print(structured_prompt, file=sys.stderr)
        print("=== GAME MASTER PROMPT END ===", file=sys.stderr)
        print("\n=== ENVIRONMENTAL CONTEXT ===", file=sys.stderr)
        print(formatted_env_context, file=sys.stderr)
        print("=== END ENVIRONMENTAL CONTEXT ===\n", file=sys.stderr)

        # Apply AI mode context to the prompt
        final_prompt = add_ai_mode_context(structured_prompt, ai_mode, children_age, expert_info)
        
        # Generate content using the AI model with our fully constructed prompt
        response = client.models.generate_content(
            model=MODEL_ID,
            contents=final_prompt
        )
        
        # Extract JSON content from the AI response text.
        json_content = extract_json_from_text(response.text)
        if not json_content:
            # Raise specific error that bypasses fallback
            raise Exception("Failed to generate valid game state")

        # For HARD difficulty, remove the 'options' array from the JSON response.
        if difficulty == 'hard' and 'options' in json_content:
            del json_content['options']

        # Standardize the datetime format in the JSON response.
        if 'datetime' in json_content:
            try:
                test_date = datetime.fromisoformat(json_content['datetime'].replace('Z', '+00:00'))
                json_content['datetime'] = test_date.isoformat().replace('+00:00', 'Z')
            except (ValueError, AttributeError):
                json_content['datetime'] = parsed_datetime.isoformat().replace('+00:00', 'Z')

        return json.dumps({
            "success": True,
            "text": json_content
        })

    except Exception as e:
        # Check if it's the specific JSON extraction error
        if "Failed to generate valid game state" in str(e):
            print(f"Game master JSON format error: {str(e)}", file=sys.stderr)
            # Return failure JSON directly
            return json.dumps({"success": False, "error": str(e)})
        else:
            print(f"Game master error: {str(e)}", file=sys.stderr)
            print(f"Full error details: {e.__class__.__name__}: {str(e)}", file=sys.stderr)
            print(f"Context received: {context}", file=sys.stderr)
             # Re-raise other exceptions for the decorator
            raise e

@with_model_fallback(primary_model=FLASH_MODEL)
def game_summary(context, options=None):
    """Generate game summary using Gemini 2.0"""
    try:
        # Make sure context is properly parsed as JSON if it's a string
        if isinstance(context, str):
            try:
                context = json.loads(context)
            except json.JSONDecodeError as e:
                print(f"JSON decode error: {e}", file=sys.stderr)
                print(f"Received context: {context}", file=sys.stderr)
                raise Exception("Invalid JSON format in context")

        options = json.loads(options) if isinstance(options, str) else options or {}
        language = options.get('language', 'en')
        
        # Extract AI mode settings
        ai_mode, children_age, expert_info = extract_ai_mode_from_options(options)
        
        base_prompt = f"""
        You are a game master summarizing an adventure. Create a JSON summary of this game with the following structure:
        
        GAME DETAILS:
        Title: {context.get('gameName', 'Unknown Adventure')}
        Difficulty: {context.get('difficulty', 'normal')}
        Scenario: {context.get('scenarioDescription', '')}
        Location: {context.get('location', {}).get('name', 'Unknown')}
        Weather: {context.get('weather', 'Unknown')}

        COMPLETE TURN HISTORY:
        {'\n'.join(f"""Turn {turn.get('turnNumber', i+1)}:
            Time: {turn.get('datetime', 'Unknown')}
            Player Action: {turn.get('action', 'None')}
            Location: {turn.get('location', 'Unknown')}
            Weather: {turn.get('weather', 'Unknown')}
            Stats:
              - Health: {turn.get('stats', {}).get('health', 100)}
              - Stamina: {turn.get('stats', {}).get('stamina', 100)}
              - Hunger: {turn.get('stats', {}).get('hunger', 100)}
              - Thirst: {turn.get('stats', {}).get('thirst', 100)}
            Inventory: {', '.join(turn.get('backpackInventory', []))}
            AI Narration: {turn.get('aiNarration', '')}
            Chosen Option: {turn.get('chosenOption', 'None')}
            """ for i, turn in enumerate(context.get('turns', [])))}

        GOALS:
        Main Goal: {context.get('goals', {}).get('main', '')}
        Active Subgoals: {', '.join(context.get('goals', {}).get('subgoals', []))}
        Completed Subgoals: {', '.join(context.get('goals', {}).get('completedSubgoals', []))}

        FINAL STATUS:
        Total Distance: {context.get('totalDistance', 0)}km
        Turns Played: {len(context.get('turns', []))}
        End Reason: {context.get('gameEndReason', 'Unknown')}

        Return EXACTLY this JSON structure:
        {{
          "title": "Adventure Title",
          "summary": "Main summary text (up to 3 paragraphs, shorter if short adventure, more detailed if long adventure. analytical but with charme but also honest. try to reference the story chronologically)",
          "stats": {{
            "finalHealth": {context.get('stats', {}).get('health', 0)},
            "finalStamina": {context.get('stats', {}).get('stamina', 0)},
            "finalHunger": {context.get('stats', {}).get('hunger', 0)},
            "finalThirst": {context.get('stats', {}).get('thirst', 0)},
            "totalDistance": {context.get('totalDistance', 0)},
            "turnsPlayed": {len(context.get('turns', []))}
          }},
          "positives": ["List of things the player did well"],
          "negatives": ["List of things that led to failure"],
          "endReason": "{context.get('gameEndReason', 'Unknown')}"
        }}

        Write the response in {language} language.
        Focus on key decisions and their impact on the story.
        Keep a serious tone appropriate for survival scenarios.
        Include specific details about weather and location challenges.
        Return ONLY the JSON structure, no additional text.
        """
        
        # Apply AI mode context to the prompt
        structured_prompt = add_ai_mode_context(base_prompt, ai_mode, children_age, expert_info)

        response = client.models.generate_content(
            model=MODEL_ID, # Changed from hardcoded "gemini-2.0-flash-exp"
            contents=structured_prompt
        )
        
        # Extract JSON from the response
        json_content = extract_json_from_text(response.text)
        if not json_content:
            # Raise specific error that bypasses fallback
            raise Exception("Failed to generate valid JSON summary")

        return json.dumps({
            "success": True,
            "summary": json_content
        })
        
    except Exception as e:
        # Check if it's the specific JSON extraction error
        if "Failed to generate valid JSON summary" in str(e):
             print(f"Game summary JSON format error: {str(e)}", file=sys.stderr)
             # Return failure JSON directly
             return json.dumps({"success": False, "error": str(e)})
        else:
            print(f"Game summary error: {str(e)}", file=sys.stderr)
            print(f"Full error details: {e.__class__.__name__}: {str(e)}", file=sys.stderr)
            print(f"Context received: {context}", file=sys.stderr)
            # Re-raise other exceptions for the decorator
            raise e

@with_model_fallback(primary_model=FLASH_THINKING_MODEL)
def generate_quiz(prompt, options=None):
    """Generate quiz questions using Gemini 2.0"""
    try:
        options = json.loads(options) if isinstance(options, str) else options or {}
        language = options.get('language', 'en')
        
        # Extract AI mode settings
        ai_mode, children_age, expert_info = extract_ai_mode_from_options(options)
        
        # Check for cancellation signal via stdin
        if sys.stdin.isatty():  # Only if running in terminal mode
            import select
            if select.select([sys.stdin], [], [], 0)[0]:  # Check if input available
                if sys.stdin.readline().strip() == 'CANCEL':
                    raise Exception("Quiz generation cancelled by user")

        location_analysis = options.get('locationAnalysis', '')
        
        print(f"=== QUIZ GENERATION START ===", file=sys.stderr)
        print(f"Language: {language}", file=sys.stderr)
        print(f"Model: {MODEL_ID}", file=sys.stderr)
        print(f"Location analysis length: {len(location_analysis)}", file=sys.stderr)
        
        structured_prompt = f"""
        Du bist ein Quizmaster für ein Survival- und Naturquiz. DEINE RESPONSE SOLLTE EINZIG UND ALLEIN DIE EXAKT VORGEGEBENE JSON STRUKTUR SEIN! Generiere die Antwort schnell und präzise.

Fragenstruktur:
10 Fragen mit steigendem Schwierigkeitsgrad (easy | medium | hard | expert) zu Natur, Flora, Fauna, Umgebung, POIs, Historie und Survival-Taktiken.
Beziehe dich auf die Standortdaten. Nutze lokale Gegebenheiten (Flüsse, Berge, Pflanzen, Tiere) für praktische Survival-Szenarien und naturbezogene Fragen.

Antwortmöglichkeiten:
Jede Frage hat 4 fundierte und glaubwürdige Antwortmöglichkeiten.

Antworten und Erklärungen:
Gib nach jeder Frage die richtige Antwort an und erkläre kurz, warum sie korrekt ist. Die Antworten sollten nicht zu lang sein, dennoch alle wichtigen Informationen enthalten.

LOCATION ANALYSIS:
{location_analysis}

        CRITICAL REQUIREMENTS:
        - Generate response QUICKLY and EFFICIENTLY
        - Keep explanations CONCISE but informative
        - category: fauna, flora or survival
        - questions starting with easy and ending with expert
        - IMPORTANT! IF {language} IS NOT GERMAN OR ENGLISH, RETURN THE QUESTIONS AND ANSWERS FOR BOTH EN AND DE IN THE {language} LANGUAGE (it = Italian, es = Spanish, fr = French, pt = Portuguese, ja = Japanese, etc.).
        1. Return EXACTLY this JSON structure:
        {{
            "quiz": [
                {{
                    "category": "fauna",
                    "difficulty": "easy",
                    "question": {{
                        "en": "english question text or {language} if {language} is neither en or de. {language} LANGUAGE (it = Italian, es = Spanish, fr = French, pt = Portuguese, ja = Japanese, etc.).",
                        "de": "german question text or {language} if {language} is neither en or de. {language} LANGUAGE (it = Italian, es = Spanish, fr = French, pt = Portuguese, ja = Japanese, etc.)."
                    }},
                    "answers": {{
                        "en": [
                            "Answer1",
                            "Answer2",
                            "Answer3",
                            "Answer4"
                        ],
                        "de": [
                            "Answer1",
                            "Answer2",
                            "Answer3",
                            "Answer4"
                        ]
                    }},
                    "correct_answer": {{
                        "en": "correct answer",
                        "de": "correct answer"
                    }},
                    "explanation": {{
                        "en": "explanation",
                        "de": "explanation"
                    }},
                    "image": "https://example.com/images/ostrich_eggs.jpg"
                }}
            ]
        }}

        2. Questions: challenging but fair
        3. All content in {language} (IF NOT de/en, use {language} for BOTH en AND de fields)
        4. Each question: exactly 4 options
        5. Explanations: brief and educational
        6. Return ONLY the EXACT JSON structure - no additional text
        """
        
        # Apply AI mode context to the prompt
        final_prompt = add_ai_mode_context(structured_prompt, ai_mode, children_age, expert_info)

        # Use MODEL_ID for the API call
        response = client.models.generate_content(
            model=MODEL_ID, # Changed from hardcoded 'gemini-2.0-flash-thinking-exp'
            contents=final_prompt
        )

        # Get the response text
        final_response = response.text
        
        print(f"Raw response length: {len(final_response)}", file=sys.stderr)
        print(f"Raw response preview: {final_response[:200]}...", file=sys.stderr)

        # Extract JSON from the response
        json_content = extract_json_from_text(final_response)
        
        if not json_content:
            print(f"JSON extraction failed. Full response:", file=sys.stderr)
            print(final_response, file=sys.stderr)
            # Raise specific error that bypasses fallback
            raise Exception("Failed to generate valid quiz data")

        # Validate the quiz structure
        if not isinstance(json_content, dict) or 'quiz' not in json_content:
            print(f"Invalid quiz structure: {json_content}", file=sys.stderr)
            raise Exception("Invalid quiz structure - missing 'quiz' key")
            
        quiz_array = json_content.get('quiz', [])
        if not isinstance(quiz_array, list) or len(quiz_array) == 0:
            print(f"Invalid quiz array: {quiz_array}", file=sys.stderr)
            raise Exception("Invalid quiz structure - 'quiz' is not a valid array")
            
        print(f"Successfully generated {len(quiz_array)} quiz questions", file=sys.stderr)
        print(f"=== QUIZ GENERATION SUCCESS ===", file=sys.stderr)

        return json.dumps({
            "success": True,
            "text": json_content
        })
        
    except Exception as e:
        print(f"=== QUIZ GENERATION ERROR ===", file=sys.stderr)
        print(f"Error type: {type(e).__name__}", file=sys.stderr)
        print(f"Error message: {str(e)}", file=sys.stderr)
        
        # Check if it's the specific JSON extraction error
        if "Failed to generate valid quiz data" in str(e) or "Invalid quiz structure" in str(e):
             print(f"Quiz generation JSON format error: {str(e)}", file=sys.stderr)
             # Return failure JSON directly
             return json.dumps({"success": False, "error": str(e)})
        else:
            print(f"Quiz generation error: {str(e)}", file=sys.stderr)
             # Re-raise other exceptions for the decorator
            raise e

@with_model_fallback(primary_model=FLASH_MODEL)
def check_image_appropriate(prompt, image_path, options=None):
    """Check if an image is appropriate for public sharing using Gemini 2.0"""
    try:
        # Load the image
        if image_path.startswith(('http://', 'https://')):
            response = requests.get(image_path)
            image_data = BytesIO(response.content)
            img = Image.open(image_data).convert('RGB')
        else:
            img = Image.open(image_path).convert('RGB')

        structured_prompt = """
        Analyze this image and determine if it's appropriate for public sharing on a nature and outdoor activities platform.
        Consider the following criteria:
        - No Screencaptures meaning species photos of desktop wallpapers, photo of monitors etc.
        - No explicit adult content
        - No graphic violence or gore
        - No hate symbols or offensive content
        - No private/sensitive information
        - Must be related to nature, outdoor activities, or relevant subjects. It may be taken indoors, may only slightly depict an animal, plant, POI etc. Surivival / bushcraft is fine as well. its mainly to determine whether or not the content is inappropriate and might harm others
        - Inform user that he can still save the image privately
        Return a JSON response with this exact structure:
        {
            "isAppropriate": true/false,
            "reason": "Brief explanation of why the image is appropriate or inappropriate"
        }
        """

        # Add debug logging
        print("=== IMAGE APPROPRIATENESS CHECK START ===", file=sys.stderr)
        print(f"Checking image: {image_path}", file=sys.stderr)

        response = client.models.generate_content(
            model=MODEL_ID, # Changed from hardcoded "gemini-2.0-flash-exp"
            contents=[structured_prompt, img]
        )
        
        # Extract JSON from the response
        json_content = extract_json_from_text(response.text)
        if not json_content:
            # Raise specific error that bypasses fallback
            raise Exception("Failed to get valid response format in check_image_appropriate")
        
        # Log the result
        print(f"Appropriateness check result: {json_content}", file=sys.stderr)
        print("=== IMAGE APPROPRIATENESS CHECK END ===\n", file=sys.stderr)
        
        return json.dumps({
            "success": True,
            "isAppropriate": json_content.get("isAppropriate", False),
            "reason": json_content.get("reason", "Unknown reason")
        })
    except Exception as e:
        # Check if it's the specific JSON extraction error
        if "Failed to get valid response format in check_image_appropriate" in str(e):
            print(f"Image check JSON format error: {str(e)}", file=sys.stderr)
             # Return failure JSON directly
            return json.dumps({"success": False, "error": str(e)})
        else:
            print(f"Error in check_image_appropriate: {str(e)}", file=sys.stderr)
            # Re-raise other exceptions for the decorator
            raise e

def add_ai_mode_context(prompt, ai_mode='default', children_age=10, expert_info=''):
    """
    Adds AI mode context to prompts based on user settings
    
    Args:
        prompt (str): Original prompt
        ai_mode (str): 'default', 'children', or 'expert'
        children_age (int): Age for children mode (5-16)
        expert_info (str): Expert information for expert mode
        
    Returns:
        str: Modified prompt with AI mode context
    """
    if ai_mode == 'children':
        ai_context = f"""
        
IMPORTANT: You are communicating with a {children_age}-year-old child. Please:
- Use age-appropriate language and vocabulary suitable for a {children_age}-year-old
- Explain concepts in simple, easy-to-understand terms
- Be encouraging and educational
- Avoid complex scientific terminology unless you explain it simply
- Keep responses engaging and fun for a {children_age}-year-old
- Focus on safety and learning
        """
        return prompt + ai_context
    
    elif ai_mode == 'expert' and expert_info.strip():
        ai_context = f"""
        
IMPORTANT: You are communicating with an expert user with the following background:
{expert_info}

Please:
- Provide detailed, technical responses appropriate for their expertise level
- Use relevant scientific/technical terminology
- Reference advanced concepts they would understand
- Tailor examples and explanations to their areas of expertise
- Provide in-depth analysis and insights
        """
        return prompt + ai_context
    
    # Default mode - no modification
    return prompt

def extract_ai_mode_from_options(options):
    """
    Extracts AI mode settings from options dictionary
    
    Args:
        options (dict): Options dictionary containing potential AI mode settings
        
    Returns:
        tuple: (ai_mode, children_age, expert_info)
    """
    ai_mode = options.get('aiMode', 'default')
    children_age = int(options.get('childrenAge', 10))
    expert_info = options.get('expertInfo', '')
    
    print(f"AI Mode Debug - Extracted from options: aiMode={ai_mode}, childrenAge={children_age}, expertInfo='{expert_info[:50]}{'...' if len(expert_info) > 50 else ''}'", file=sys.stderr)
    
    return ai_mode, children_age, expert_info

@with_model_fallback(primary_model=FLASH_THINKING_MODEL)
def create_biome_analysis(biome_data, options=None):
    """Create comprehensive biome analysis with structured JSON output"""
    options = options or {}
    
    # Extract language and AI mode settings
    language = options.get('language', 'en')
    ai_mode, children_age, expert_info = extract_ai_mode_from_options(options)
    
    # Define the expected JSON structure with realistic examples for better AI guidance
    structure_template = """{
  "topPredator": {
    "name": "Brown Bear",
    "latinName": "Ursus arctos", 
    "dangerLevel": 9,
    "habitat": "Dense forests, mountainous regions",
    "behavior": "Opportunistic omnivore, territorial during salmon runs, hibernates in winter",
    "occurrences": 12
  },
  "predatorBalance": {
    "predators": 24,
    "prey": 156,
    "ratio": "1:6.5",
    "assessment": "Healthy predator-prey balance supports ecosystem stability"
  },
  "biodiversity": {
    "score": 7.8,
    "status": "High",
    "description": "Rich ecosystem with excellent species variety and habitat diversity",
    "keyIndicators": ["High species richness", "Stable food webs", "Diverse habitat types", "Minimal invasive species"]
  },
  "ecologicalThreats": [
    {
      "threat": "Habitat Fragmentation",
      "severity": "High",
      "impact": 85,
      "description": "Roads and development divide natural habitats into smaller patches",
      "consequences": "Reduced wildlife corridors and genetic isolation of species populations"
    },
    {
      "threat": "Invasive Species",
      "severity": "Medium", 
      "impact": 60,
      "description": "Non-native plants and animals outcompete local species",
      "consequences": "Disruption of native food webs and ecosystem balance"
    }
  ],
     "toxicAnimals": [
     {
       "name": "Timber Rattlesnake",
       "latinName": "Crotalus horridus",
       "toxicityLevel": 8,
       "dangerLevel": 8,
       "habitat": "Rocky outcrops, dense woodlands",
       "symptoms": ["Severe pain", "Swelling", "Tissue damage", "Systemic effects"],
       "avoidance": "Watch footing on rocky areas, listen for rattle sound, wear proper boots"
     },
     {
       "name": "Black Widow Spider",
       "latinName": "Latrodectus mactans",
       "toxicityLevel": 7,
       "dangerLevel": 7,
       "habitat": "Dark, undisturbed areas, wood piles, sheds",
       "symptoms": ["Muscle cramps", "Abdominal pain", "Breathing difficulty", "Sweating"],
       "avoidance": "Check before reaching into dark spaces, wear gloves when handling wood"
     }
   ],
  "keyPlant": {
    "name": "White Oak",
    "latinName": "Quercus alba",
    "benefits": ["Provides acorns for wildlife", "Excellent shelter material", "Tannins for leather processing"],
    "uses": ["Emergency food source (acorns)", "Construction material", "Firewood"],
    "occurrences": 34
  },
  "resources": {
    "waterSources": [
      {"type": "Mountain Springs", "count": 3, "quality": "Excellent", "accessibility": "Moderate"},
      {"type": "Forest Streams", "count": 8, "quality": "Good", "accessibility": "Easy"}
    ],
    "shelterMaterials": [
      {"material": "Fallen Logs", "abundance": "High", "suitability": "Excellent"},
      {"material": "Dense Pine Boughs", "abundance": "High", "suitability": "Good"}
    ],
    "ediblePlants": [
      {"plant": "Wild Blackberries", "season": "Late Summer", "nutrition": "High", "safety": "Safe"},
      {"plant": "Acorns", "season": "Fall", "nutrition": "High", "safety": "Process Required"}
    ],
    "fireResources": [
      {"resource": "Dry Hardwood", "abundance": "High", "burnQuality": "Excellent"},
      {"resource": "Birch Bark", "abundance": "Medium", "burnQuality": "Excellent"}
    ]
  },
     "waterQuality": {
     "naturalSources": [
       {
         "source": "Mountain Springs",
         "quality": "Excellent",
         "flowRate": "Steady",
         "contamination": "Low",
         "assessment": "Clear, cold, mineral-rich water from underground sources"
       },
       {
         "source": "Forest Streams",
         "quality": "Good",
         "flowRate": "Variable",
         "contamination": "Medium",
         "assessment": "Generally safe but may contain bacteria from wildlife"
       }
     ],
     "purificationMethods": [
       {"method": "Boiling", "effectiveness": "99%", "time": "10-15 minutes", "notes": "Kills bacteria, viruses, parasites"},
       {"method": "UV Sterilization", "effectiveness": "95%", "time": "5 minutes", "notes": "Requires clear water, portable devices available"}
     ],
     "contaminationRisks": [
       {"risk": "Giardia", "source": "Animal waste", "symptoms": "Diarrhea, cramping", "prevention": "Boil or filter all water"},
       {"risk": "E. coli", "source": "Fecal contamination", "symptoms": "Severe illness", "prevention": "Avoid stagnant sources"}
     ]
   },
  "venomousPlants": [
    {
      "name": "Poison Ivy",
      "latinName": "Toxicodendron radicans",
      "toxicity": "High",
      "identification": ["Three leaflets", "Reddish stems", "Waxy appearance", "Grows as vine or shrub"],
      "symptoms": ["Severe rash", "Blistering", "Intense itching", "Swelling"],
      "treatment": ["Wash immediately with soap", "Apply cool compresses", "Use antihistamines", "Seek medical help for severe cases"],
      "season": "Spring-Fall"
    }
  ],
  "diseaseVectors": [
    {
      "vector": "Deer Ticks",
      "diseases": ["Lyme Disease", "Rocky Mountain Spotted Fever"],
      "habitat": "Tall grass, wooded areas, leaf litter",
      "season": "Spring-Fall",
      "prevention": "Long pants tucked into socks, insect repellent with DEET, daily tick checks",
      "identification": "Small, dark, spider-like appearance, embed deeply in skin",
      "removal": "Use fine-tip tweezers, pull straight up steadily, clean wound"
    }
  ],
  "terrainHazards": [
    {
      "hazard": "Flash Floods",
      "riskLevel": "High",
      "indicators": ["Dark clouds upstream", "Rising water levels", "Debris in water", "Distant thunder"],
      "prevention": "Avoid camping in washes, check weather forecasts, have escape routes",
      "response": "Move to higher ground immediately, never drive through flood water",
      "season": "Spring, Summer storms"
    }
  ],
  "medicinalPlants": [
    {
      "name": "White Willow",
      "latinName": "Salix alba",
      "uses": ["Pain relief", "Fever reduction", "Anti-inflammatory"],
      "preparation": ["Harvest inner bark in spring", "Dry for 2-3 weeks", "Brew as tea: 1 tsp per cup", "Steep 10-15 minutes"],
      "dosage": "1-2 cups tea daily",
      "warnings": ["Avoid if allergic to aspirin", "Not for children under 16"],
      "availability": "Spring bark harvest",
      "identification": ["Narrow leaves", "Drooping branches", "Found near water"]
    }
  ],
  "seasonalFood": {
    "spring": [
      {
        "food": "Wild Asparagus",
        "availability": "Early Spring",
        "identification": ["Thin green spears", "6-8 inches tall", "Ferny appearance when mature"],
        "preparation": ["Snap at natural break", "Steam or sauté", "Eat raw when young"],
        "nutrition": "High in vitamins A, C, K",
        "warnings": "None - generally safe"
      }
    ],
    "summer": [
      {
        "food": "Wild Blackberries",
        "availability": "Mid-Late Summer",
        "identification": ["Dark purple-black berries", "Thorny canes", "Three-part leaves"],
        "preparation": ["Eat fresh", "Make preserves", "Dry for storage"],
        "nutrition": "High in vitamin C, antioxidants",
        "warnings": "Watch for thorns, avoid roadside plants"
      }
    ],
    "fall": [
      {
        "food": "Acorns",
        "availability": "Fall",
        "identification": ["Oval nuts from oak trees", "Cap on one end", "Brown when ripe"],
        "preparation": ["Shell and grind", "Leach tannins with water", "Dry as flour"],
        "nutrition": "High carbohydrates, protein",
        "warnings": "Must leach tannins - bitter raw"
      }
    ],
    "winter": [
      {
        "food": "Pine Needles",
        "availability": "Year-round",
        "identification": ["Evergreen needles", "Resinous smell", "Five-needle clusters preferred"],
        "preparation": ["Tea from young needles", "Don't brew too strong", "Vitamin C source"],
        "nutrition": "Vitamin C, minerals",
        "warnings": "Avoid Ponderosa Pine, not for pregnant women"
      }
    ]
  },
  "naturalIndicators": [
    {
      "indicator": "Bee Activity",
      "meaning": "Water source within 3 miles",
      "observations": ["Heavy bee traffic", "Consistent flight direction", "Multiple bee species"],
      "action": "Follow bee flight path, especially in morning",
      "reliability": "High",
      "timeframe": "Active daylight hours"
    }
  ]
}"""

    # Build detailed species data for the prompt
    flora_data = biome_data.get('flora', {})
    fauna_data = biome_data.get('fauna', {})
    flora_statistics = biome_data.get('floraStatistics', {})
    fauna_statistics = biome_data.get('faunaStatistics', {})
    landscape_data = biome_data.get('landscapeFeatures', {})
    
    # Format flora data with statistics
    flora_text = ""
    for subcategory, species_list in flora_data.items():
        if species_list:
            # Get statistics for this subcategory
            stats = flora_statistics.get(subcategory, {})
            total_occurrences = stats.get('totalOccurrences', 0)
            unique_species = stats.get('uniqueSpeciesCount', len(species_list))
            
            # Add subcategory header with statistics
            flora_text += f"\n{subcategory.replace('_', ' ').title()} ({unique_species} species, {total_occurrences} total occurrences):\n"
            
            # Add top species
            top_species = species_list[:10]  # Top 10 per subcategory
            species_entries = [f"  • {species.get('scientificName', 'Unknown')} ({species.get('vernacularName', 'Unknown')}) - {species.get('occurrences', 0)} occurrences" for species in top_species]
            flora_text += "\n".join(species_entries)
    
        # Format fauna data with statistics
    fauna_text = ""
    for subcategory, species_list in fauna_data.items():
        if species_list:
            # Get statistics for this subcategory
            stats = fauna_statistics.get(subcategory, {})
            total_occurrences = stats.get('totalOccurrences', 0)
            unique_species = stats.get('uniqueSpeciesCount', len(species_list))
            
            # Add subcategory header with statistics
            fauna_text += f"\n{subcategory.replace('_', ' ').title()} ({unique_species} species, {total_occurrences} total occurrences):\n"
            
            # Add top species
            top_species = species_list[:10]  # Top 10 per subcategory
            species_entries = [f"  • {species.get('scientificName', 'Unknown')} ({species.get('vernacularName', 'Unknown')}) - {species.get('occurrences', 0)} occurrences" for species in top_species]
            fauna_text += "\n".join(species_entries)
    
    # Format landscape data
    landscape_text = ""
    for category, features in landscape_data.items():
        if features:
            feature_entries = [f"  • {feature.get('type', 'Unknown')}: {feature.get('count', 0)}" for feature in features[:8]]
            landscape_text += f"\n{category.replace('_', ' ').title()}:\n" + "\n".join(feature_entries)

    # Calculate comprehensive fauna statistics for predator-prey analysis
    total_predators = 0
    total_prey = 0
    total_fauna_species = 0
    
    # Predator categories (carnivores and omnivores that hunt)
    predator_categories = ['birds', 'mammals', 'reptiles', 'fish']
    prey_categories = ['mammals', 'birds', 'reptiles', 'amphibians', 'fish', 'invertebrates']
    
    # Count predators and prey from actual fauna data
    for subcategory, species_list in fauna_data.items():
        total_fauna_species += len(species_list)
        
        # Estimate predators vs prey based on subcategory and species analysis
        if subcategory in ['birds']:
            # Birds: ~30% raptors/predators, 70% prey
            predator_count = int(len(species_list) * 0.3)
            prey_count = len(species_list) - predator_count
        elif subcategory in ['mammals']:
            # Mammals: ~25% carnivores/large omnivores, 75% herbivores/small mammals
            predator_count = int(len(species_list) * 0.25)
            prey_count = len(species_list) - predator_count
        elif subcategory in ['reptiles']:
            # Reptiles: ~40% predators (snakes, large lizards), 60% prey
            predator_count = int(len(species_list) * 0.4)
            prey_count = len(species_list) - predator_count
        elif subcategory in ['fish']:
            # Fish: ~35% predatory fish, 65% prey fish
            predator_count = int(len(species_list) * 0.35)
            prey_count = len(species_list) - predator_count
        elif subcategory in ['amphibians']:
            # Amphibians: mostly prey, ~10% predators
            predator_count = int(len(species_list) * 0.1)
            prey_count = len(species_list) - predator_count
        else:
            # Invertebrates: mostly prey, ~15% predators
            predator_count = int(len(species_list) * 0.15)
            prey_count = len(species_list) - predator_count
            
        total_predators += predator_count
        total_prey += prey_count
    
    # Calculate biodiversity score based on multiple factors
    flora_diversity = len([species for subcat in flora_data.values() for species in subcat])
    fauna_diversity = total_fauna_species
    landscape_diversity = sum(len(features) for features in landscape_data.values())
    
    # Biodiversity scoring algorithm (0-10 scale)
    base_score = min(10, (flora_diversity / 50) + (fauna_diversity / 30) + (landscape_diversity / 20))
    
    # Adjust for ecosystem balance
    if total_prey > 0:
        predator_prey_ratio = total_predators / total_prey
        balance_factor = 1.0 if 0.1 <= predator_prey_ratio <= 0.3 else 0.8
        biodiversity_score = round(base_score * balance_factor, 1)
    else:
        biodiversity_score = round(base_score * 0.7, 1)
    
    prompt = f"""You are a survival expert creating a comprehensive biome analysis. Use the provided species data to create realistic, detailed survival information.

LOCATION: {biome_data.get('locationDetails', {}).get('closestCity', 'Unknown')}, {biome_data.get('locationDetails', {}).get('country', 'Unknown')}
BIOME: {biome_data.get('biomeInfo', {}).get('biome', 'Unknown')}
ECOREGION: {biome_data.get('biomeInfo', {}).get('ecoregion', 'Unknown')}

FLORA SPECIES ANALYSIS:{flora_text or "\nNo flora data available"}

FAUNA SPECIES ANALYSIS:{fauna_text or "\nNo fauna data available"}

LANDSCAPE FEATURES:{landscape_text or "\nNo landscape data available"}

CALCULATED ECOSYSTEM METRICS:
- Total Species: {total_fauna_species} fauna, {flora_diversity} flora
- Predator Count: {total_predators}
- Prey Count: {total_prey}
- Predator-Prey Ratio: {round(total_predators/total_prey, 3) if total_prey > 0 else 0}
- Calculated Biodiversity Score: {biodiversity_score}/10

Return ONLY this JSON structure in {language}, following the examples exactly:

{structure_template}

🔴 MANDATORY: You MUST include ALL sections from the JSON template above, including ecologicalThreats!

🌍 LANGUAGE REQUIREMENT: ALL text content MUST be in {language.upper()} language (de=German, en=English, es=Spanish, fr=French, etc.). 
This includes: names, descriptions, symptoms, treatments, preparation steps, warnings, assessments, and ALL other text fields.
Do NOT mix languages - everything must be consistently in {language.upper()}.

CRITICAL QUALITY REQUIREMENTS:

1. SPECIES ACCURACY: Use ONLY species from the provided lists above - match scientific names exactly
2. REALISTIC CONTENT: Base all information on actual biology and ecology, not generic descriptions
3. DETAILED DESCRIPTIONS: Follow example format with specific, actionable information
4. PROPER FORMATTING: Arrays must have detailed objects, not simple strings

SPECIFIC FIELD REQUIREMENTS:

🏆 TOP PREDATOR: Choose from provided fauna with highest danger potential
🧮 PREDATOR BALANCE: Use calculated numbers above (predators: {total_predators}, prey: {total_prey})
🌿 BIODIVERSITY: Use score {biodiversity_score}, explain with specific ecosystem indicators
☠️ TOXIC ANIMALS: Include dangerLevel (1-10) field for skull display, specific symptoms
🌱 KEY PLANT: Choose most abundant/useful species from flora list
🏗️ RESOURCES: Reference specific landscape features (vegetation, water, geology types)
💧 WATER QUALITY: Comprehensive sources, detailed purification methods, specific risks
🍄 VENOMOUS PLANTS: Detailed identification, symptoms, treatment arrays
🦟 DISEASE VECTORS: Regional diseases, specific prevention/removal methods
⛰️ TERRAIN HAZARDS: Location-appropriate hazards with detailed responses
💊 MEDICINAL PLANTS: Detailed preparation steps, specific dosages, warnings
🍯 SEASONAL FOOD: Use "food" field, detailed preparation, nutrition info
👁️ NATURAL INDICATORS: Include "timeframe" field, specific observation times
🚨 ECOLOGICAL THREATS: MANDATORY SECTION - Include region-specific threats with severity, impact percentage, detailed descriptions and consequences

QUALITY EXAMPLES TO FOLLOW:
- Identification: ["Three leaflets", "Reddish stems", "Waxy appearance"]
- Preparation: ["Harvest inner bark in spring", "Dry for 2-3 weeks", "Brew as tea"]
- Symptoms: ["Severe pain", "Swelling", "Tissue damage"]
- Prevention: "Long pants tucked into socks, insect repellent with DEET"

MAX ITEMS: venomousPlants(8), diseaseVectors(6), terrainHazards(5), medicinalPlants(10), seasonalFood(5/season), naturalIndicators(8), toxicAnimals(6), ecologicalThreats(5)

{add_ai_mode_context("", ai_mode, children_age, expert_info)}

🔴 CRITICAL: Generate ALL content in {language.upper()} language only. No English text if language != 'en'.
🔴 Scientific names can remain in Latin, but ALL descriptions, symptoms, treatments must be in {language.upper()}.
🔴 ECOLOGICAL THREATS IS MANDATORY - Do NOT skip this section!

JSON only, no explanations:"""

    try:
        print(f"=== BIOME ANALYSIS START ===", file=sys.stderr)
        print(f"Language: {language}, AI Mode: {ai_mode}", file=sys.stderr)
        
        # Debug: Log what flora/fauna data we're receiving
        print(f"Flora subcategories available: {list(flora_data.keys())}", file=sys.stderr)
        print(f"Fauna subcategories available: {list(fauna_data.keys())}", file=sys.stderr)
        print(f"Landscape categories available: {list(landscape_data.keys())}", file=sys.stderr)
        
        # Debug: Log species counts per subcategory with statistics
        for subcategory, species_list in flora_data.items():
            stats = flora_statistics.get(subcategory, {})
            print(f"Flora {subcategory}: {len(species_list)} species (top 50), {stats.get('uniqueSpeciesCount', 0)} total unique, {stats.get('totalOccurrences', 0)} occurrences", file=sys.stderr)
        for subcategory, species_list in fauna_data.items():
            stats = fauna_statistics.get(subcategory, {})
            print(f"Fauna {subcategory}: {len(species_list)} species (top 50), {stats.get('uniqueSpeciesCount', 0)} total unique, {stats.get('totalOccurrences', 0)} occurrences", file=sys.stderr)
        for category, features in landscape_data.items():
            print(f"Landscape {category}: {len(features)} features", file=sys.stderr)
        
        # Debug: Log the prompt sections
        print(f"PROMPT FLORA SECTION (first 500 chars): {flora_text[:500]}...", file=sys.stderr)
        print(f"PROMPT FAUNA SECTION (first 500 chars): {fauna_text[:500]}...", file=sys.stderr)
        print(f"PROMPT LANDSCAPE SECTION (first 500 chars): {landscape_text[:500]}...", file=sys.stderr)
        
        result = client.models.generate_content(
            model=MODEL_ID,
            contents=prompt,
            config=GenerateContentConfig(
                temperature=0.3,
                top_p=0.8,
                top_k=40,
                max_output_tokens=12288
            )
        )
        
        response_text = result.text.strip()
        
        # Clean up the response to extract JSON
        if '```json' in response_text:
            response_text = response_text.split('```json')[1].split('```')[0].strip()
        elif '```' in response_text:
            response_text = response_text.split('```')[1].split('```')[0].strip()
        
        # Try to parse as JSON to validate
        try:
            parsed_json = json.loads(response_text)
            print(f"=== BIOME ANALYSIS SUCCESS ===", file=sys.stderr)
            return json_dumps_utf8({"success": True, "text": parsed_json})
        except json.JSONDecodeError as e:
            print(f"JSON parsing error: {e}", file=sys.stderr)
            print(f"Response text: {response_text[:1000]}...", file=sys.stderr)
            
            # Try multiple JSON recovery strategies
            recovery_attempts = [
                # Strategy 1: Clean whitespace
                response_text.replace('\n', ' ').replace('\r', '').replace('\t', ' '),
                
                # Strategy 2: Find last complete JSON object
                response_text[:response_text.rfind('}') + 1] if '}' in response_text else response_text,
                
                # Strategy 3: Find last complete JSON array
                response_text[:response_text.rfind(']') + 1] if ']' in response_text else response_text,
                
                # Strategy 4: Remove trailing incomplete content
                response_text.rstrip(',').rstrip()
            ]
            
            for i, attempt in enumerate(recovery_attempts):
                try:
                    parsed_json = json.loads(attempt)
                    print(f"=== BIOME ANALYSIS SUCCESS (recovery strategy {i+1}) ===", file=sys.stderr)
                    return json_dumps_utf8({"success": True, "text": parsed_json})
                except json.JSONDecodeError:
                    continue
            
            # If all recovery attempts fail, re-raise to trigger model fallback
            print(f"=== JSON RECOVERY FAILED - TRIGGERING FALLBACK ===", file=sys.stderr)
            raise e
                
    except Exception as e:
        print(f"=== BIOME ANALYSIS ERROR ===", file=sys.stderr)
        print(f"Error: {str(e)}", file=sys.stderr)
        # Re-raise the exception to trigger model fallback
        raise e

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "text"
    prompt = sys.argv[2] if len(sys.argv) > 2 else "Hello, Gemini!"
    # Handle image_url: Set to None if it's 'NONE' or not provided
    image_url_arg = sys.argv[3] if len(sys.argv) > 3 else None
    image_url = None if image_url_arg == 'NONE' else image_url_arg
    options = sys.argv[4] if len(sys.argv) > 4 else None
    
    # Update the response selection
    response = None
    if mode == "vision":
        response = analyze_image(prompt, image_url, options)
    elif mode == "search":
        response = search_and_generate(prompt)
    elif mode == "flash":
        response = flash_chat(prompt, image_url, options)
    elif mode == "biome":
        response = analyze_biome(prompt, options)
    elif mode == "analyze_biome":  # Add the new command for API biome analysis
        response = analyze_biome(prompt, options)
    elif mode == "weather":
        response = analyze_weather(prompt, options)
    elif mode == "info":
        response = analyze_info(prompt, options)
    elif mode == "scenarios":
        response = generate_scenarios(prompt, options)
    elif mode == "game_setup":
        response = game_setup(prompt, options)
    elif mode == "game_master":
        response = game_master(prompt, options)
    elif mode == "game_summary":
        response = game_summary(prompt, options)
    elif mode == "quiz":
        response = generate_quiz(prompt, options)
    elif mode == "check_appropriate":
        response = check_image_appropriate(prompt, image_url, options)
    elif mode == "create_biome_analysis":
        biome_data = json.loads(prompt)
        response = create_biome_analysis(biome_data, json.loads(options) if options else {})
    else:
        response = generate_content(prompt)
    
    # Print the JSON response first
    print(response)
    
    # Then print debug info to stderr instead of stdout
    print(f"Python script received args: mode={mode}, prompt={prompt}, image={image_url}, options={options}", file=sys.stderr) 