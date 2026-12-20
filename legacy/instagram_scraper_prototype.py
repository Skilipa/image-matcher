import time
import requests
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from PIL import Image
import cv2
import numpy as np
import os # Needed for file management

# --- CONFIGURATION ---
INFLUENCER_URL = "https://www.instagram.com/influencer_handle/" # &lt;-- REPLACE THIS
TARGET_IMAGE_PATH = "screenshot_profile_pic.jpg" # &lt;-- REPLACE THIS
MAX_TOTAL_FOLLOWERS = 1000 # Safety break to prevent infinite loop
POLL_DELAY_SECONDS = 3 # Time to wait after scrolling for new content to load

# --- 1. HASHING/COMPARISON FUNCTIONS (Keep these as they were) ---
# (Insert load_and_preprocess_image, calculate_image_descriptor, compare_images here)
# ... [Paste functions from the previous answer here] ...
# For brevity, assume these are functional and defined above:
# def load_and_preprocess_image(image_path): ...
# def calculate_image_descriptor(img_pil): ...
# def compare_images(target_descriptors, candidate_img_cv): ...


def setup_driver():
    """Sets up the headless Chrome WebDriver."""
    # IMPORTANT: Update the path to your chromedriver executable if necessary
    service = Service('/path/to/chromedriver') 
    options = webdriver.ChromeOptions()
    options.add_argument("--headless")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    # Optional: Add user-agent to mimic a real browser
    options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36")
    driver = webdriver.Chrome(service=service, options=options)
    return driver

def scrape_follower_profiles(driver, influencer_url):
    """
    Navigates to the influencer's page, switches to the Followers tab, 
    scrolls dynamically, and collects (Image_Path, Username) pairs.
    """
    print("Navigating to influencer page...")
    driver.get(influencer_url)

    # Use WebDriverWait to ensure the page is fully loaded before proceeding
    wait = WebDriverWait(driver, 20)

    # --- CRITICAL: Selector Discovery ---
    # 1. Click the Followers tab (if necessary)
    # You MUST find the selector for the "Followers" button/tab on the profile page.
    FOLLOWERS_TAB_SELECTOR = 'div[role="tab"][aria-selected="true"]' # EXAMPLE: Adjust this!

    try:
        print("Waiting for Followers tab to load...")
        # Wait until the tab is clickable or visible to switch focus
        wait.until(EC.element_to_be_clickable((By.XPATH, '//div[contains(@aria-label, "Followers")]'))).click()
        time.sleep(3) # Give time for the follower list to render after switching tab
    except Exception as e:
        print(f"Warning: Could not switch to Followers tab easily, trying to scrape current view. Error: {e}")

    # 2. Identify the structure for individual profiles
    # This selector must grab the entire container for one follower's data (Profile Pic + Username)
    PROFILE_CONTAINER_SELECTOR = 'div.profile-grid__item' # EXAMPLE: Adjust this!

    # 3. Initialize tracking variables
    all_profiles_data = {} # Dictionary to store {Username: Image_Path}

    print("Starting dynamic scrolling and scraping loop...")

    scroll_count = 0
    last_profile_count = 0

    while scroll_count < MAX_TOTAL_FOLLOWERS:
        # --- Step A: Find all currently visible profiles ---
        try:
            profile_elements = driver.find_elements(By.CSS_SELECTOR, PROFILE_CONTAINER_SELECTOR)
            current_count = len(profile_elements)

            # --- Step B: Extract data from visible elements ---
            new_profiles_found = 0
            for element in profile_elements:
                try:
                    # 1. Get Username (Often in a specific span/div)
                    username_element = element.find_element(By.XPATH, './h3/a') # EXAMPLE selector for username link
                    username = username_element.get_attribute('href').split('/')[-1]

                    # 2. Get Image URL (Often the <img> tag inside the card)
                    img_element = element.find_element(By.TAG_NAME, 'img')
                    image_url = img_element.get_attribute('src')

                    if image_url and username:
                        # Check if we already processed this user to avoid duplicates
                        if username not in all_profiles_data:
                            print(f"  -> Found New Profile: {username}")
                            all_profiles_data[username] = {"url": image_url, "path": None}
                            new_profiles_found += 1

                except Exception as e:
                    # This catches errors on individual profile elements
                    print(f"Error parsing individual profile data: {e}")
                    pass

            print(f"[Status] Total unique profiles captured so far: {len(all_profiles_data)}")

            # --- Step C: Check for end condition ---
            if current_count == last_profile_count and scroll_count > 0:
                print("Reached end of dynamically loaded content.")
                break

            last_profile_count = current_count
            scroll_count += 1

            # --- Step D: Perform Scroll Action ---
            # Scroll to the bottom to trigger more content loading
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            print(f"--- Scrolled down ({scroll_count}/{MAX_TOTAL_FOLLOWERS}). Waiting for content load... ---")

            # Wait for the DOM to update after scrolling
            time.sleep(POLL_DELAY_SECONDS) 

        except Exception as e:
            print(f"An unexpected error occurred during the main loop: {e}")
            break

    # --- Finalization: Download all captured images ---
    print("\n--- Finalizing: Downloading images and processing ---")

    final_results = []
    for username, data in all_profiles_data.items():
        image_url = data["url"]
        if image_url:
            try:
                # Download the image
                img_response = requests.get(image_url, timeout=15)
                img_response.raise_for_status()

                # Save locally
                local_path = os.path.join(os.getcwd(), f"{username}_profile.jpg")
                with open(local_path, 'wb') as f:
                    f.write(img_response.content)

                data["path"] = local_path
                final_results.append((username, local_path))
            except requests.exceptions.RequestException as e:
                print(f"Could not download image for {username}: {e}")

    return final_results


# --- 3. MAIN EXECUTION ---
def main():
    # 1. Prepare the Target Image
    target_img_pil = load_and_preprocess_image(TARGET_IMAGE_PATH)
    if not target_img_pil: return

    target_kp, target_desc = calculate_image_descriptor(target_img_pil)
    if not target_kp or not target_desc:
        print("Failed to generate target image descriptors. Exiting.")
        return

    print("\n[SUCCESS] Target image processed. Ready for comparison.")

    # 2. Setup Scraper and Scrape
    driver = setup_driver()
    try:
        # Get the list of (Username, Local_Image_Path)
        profile_list = scrape_follower_profiles(driver, INFLUENCER_URL)

        print(f"\n--- Starting Comparison on {len(profile_list)} Profiles ---")

        found_matches = []

        for username, local_path in profile_list:
            print(f"-> Testing {username}...")

            # Load the candidate image for comparison
            candidate_img_pil = Image.open(local_path).convert("RGB")
            candidate_img_cv = cv2.cvtColor(np.array(candidate_img_pil), cv2.COLOR_RGB2GRAY)

            # Perform comparison
            is_match, score = compare_images(target_desc, candidate_img_cv)

            if is_match:
                print(f"\n!!! *** HIGH MATCH FOUND *** !!!")
                print(f"MATCHED USERNAME: {username}")
                print(f"SIMILARITY SCORE: {score}")
                found_matches.append((username, local_path))
                # If you want to stop immediately upon finding a match:
                # break 

        print("\n=====================================================")
        if found_matches:
            print(f"FINAL REPORT: Found {len(found_matches)} potential matches.")
        else:
            print("FINAL REPORT: No strong matches found.")
        print("=====================================================")

    finally:
        driver.quit()

if __name__ == "__main__":
    # Ensure you have the required functions defined or imported before running main()
    main()
