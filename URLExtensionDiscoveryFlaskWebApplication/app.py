import os
import io
import csv
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse

from flask import Flask, request, render_template_string, send_file, redirect, url_for

# --- Configuration and Setup ---

# HTML template embedded directly into the Python file
INDEX_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Discover URL Data</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700&display=swap" rel="stylesheet">
    <style>
        body { font-family: 'Inter', sans-serif; background-color: #f8f9fa; }
        .card { box-shadow: 0 10px 15px -3px rgba(0, 0, 0, 0.1), 0 4px 6px -2px rgba(0, 0, 0, 0.05); }
        .result-table th, .result-table td { padding: 12px 16px; text-align: left; }
        .result-table thead { background-color: #e9ecef; }
    </style>
</head>
<body class="p-4 md:p-8 min-h-screen flex items-start justify-center">

    <div class="w-full max-w-4xl mt-10">
        <header class="text-center mb-10">
            <h1 class="text-4xl font-extrabold text-gray-800 tracking-tight">
                URL Discovery Tool
            </h1>
            <p class="mt-2 text-lg text-gray-600">
                Resolve redirects and extract connected URL extensions from a single page.
            </p>
        </header>

        <!-- Input Form -->
        <div class="bg-white card rounded-xl p-6 mb-10">
            <form method="POST" action="/discover" class="space-y-4">
                <label for="url_input" class="block text-sm font-medium text-gray-700">Enter a URL (e.g., https://example.com or a shortened link):</label>
                <input type="url" id="url_input" name="url_input" required
                       placeholder="https://www.app.ip.com or https://bit.ly/example"
                       class="mt-1 block w-full px-4 py-3 border border-gray-300 rounded-lg focus:ring-blue-500 focus:border-blue-500 shadow-sm transition duration-150 ease-in-out">
                
                <button type="submit"
                        class="w-full py-3 px-4 border border-transparent rounded-lg shadow-md text-white font-semibold bg-blue-600 hover:bg-blue-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-500 transition duration-150 ease-in-out">
                    Discover URL Data
                </button>
            </form>
        </div>

        <!-- Results Display -->
        {% if results %}
        <div class="space-y-8">
            <h2 class="text-2xl font-bold text-gray-800">Discovery Results for: {{ original_url }}</h2>

            <!-- Redirection Chain (Lengthened URL) -->
            <div class="bg-white card rounded-xl p-6">
                <h3 class="text-xl font-semibold mb-4 text-blue-700">1. Redirection Chain (Lengthened URL)</h3>
                <p class="text-sm text-gray-500 mb-4">The path taken to reach the final page:</p>
                <div class="bg-gray-50 p-4 rounded-lg overflow-x-auto">
                    <ol class="list-decimal pl-5 space-y-2">
                        {% for entry in results.redirect_chain %}
                            <li class="text-gray-700 text-sm break-words">
                                <span class="font-mono text-xs text-green-600">{{ entry.status_code }}</span> 
                                &rarr; 
                                <a href="{{ entry.url }}" target="_blank" class="text-blue-500 hover:underline">{{ entry.url }}</a>
                            </li>
                        {% endfor %}
                    </ol>
                    <p class="mt-4 text-green-700 font-medium">Final Destination: <a href="{{ results.final_url }}" target="_blank" class="text-blue-500 hover:underline">{{ results.final_url }}</a></p>
                </div>
            </div>

            <!-- Extracted Extensions (Linked URLs) -->
            <div class="bg-white card rounded-xl p-6">
                <div class="flex justify-between items-center mb-4">
                    <h3 class="text-xl font-semibold text-blue-700">2. Extracted URL Extensions ({{ results.links|length }} found)</h3>
                    <form method="GET" action="{{ url_for('download_csv') }}">
                        <input type="hidden" name="data_key" value="{{ data_key }}">
                        <button type="submit"
                                class="bg-green-500 hover:bg-green-600 text-white text-sm font-medium py-2 px-4 rounded-lg transition duration-150 ease-in-out">
                            Download CSV
                        </button>
                    </form>
                </div>
                
                <div class="overflow-x-auto">
                    <table class="w-full result-table text-sm border border-gray-200 rounded-lg">
                        <thead>
                            <tr>
                                <th class="w-1/12">#</th>
                                <th class="w-1/12">Type</th>
                                <th class="w-10/12">URL Extension</th>
                            </tr>
                        </thead>
                        <tbody>
                            {% for link in results.links %}
                            <tr class="border-t hover:bg-gray-50">
                                <td class="text-gray-500">{{ loop.index }}</td>
                                <td class="font-medium {% if link.is_internal %}text-purple-600{% else %}text-orange-600{% endif %}">{{ 'Internal' if link.is_internal else 'External' }}</td>
                                <td class="break-words">
                                    <a href="{{ link.url }}" target="_blank" class="text-gray-700 hover:text-blue-500 transition duration-150">{{ link.url }}</a>
                                </td>
                            </tr>
                            {% endfor %}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
        {% elif error %}
        <!-- Error Message -->
        <div class="bg-red-100 border border-red-400 text-red-700 px-4 py-3 rounded-lg relative" role="alert">
            <strong class="font-bold">Error:</strong>
            <span class="block sm:inline">{{ error }}</span>
        </div>
        {% endif %}

    </div>
</body>
</html>
"""

# Store results temporarily for CSV download (In a real app, use a database like Firestore)
# We use a simple dictionary here, keyed by a temporary ID (data_key)
temporary_data_store = {}


def is_valid_url(url):
    """Simple check for URL validity."""
    try:
        result = urlparse(url)
        return all([result.scheme, result.netloc])
    except ValueError:
        return False

def get_domain(url):
    """Extracts the base domain for internal/external checking."""
    return urlparse(url).netloc

def discover_url_data(target_url):
    """
    Performs the shallow crawl: resolves redirects and extracts links.
    Returns: A dictionary with 'redirect_chain', 'final_url', and 'links'.
    """
    results = {
        'redirect_chain': [],
        'final_url': target_url,
        'links': []
    }
    
    # Prepend scheme if missing for robust requests (default to https)
    if not target_url.startswith(('http://', 'https://')):
        target_url = 'https://' + target_url

    try:
        # Use a session for better connection pooling, and short timeout for efficiency
        with requests.Session() as session:
            # Set a high timeout to prevent the Flask worker from hanging indefinitely
            response = session.get(target_url, timeout=10, allow_redirects=True)
            response.raise_for_status() # Raise HTTPError for bad responses (4xx or 5xx)

            # --- 1. Redirection Chain (Lengthened URL) ---
            
            # The initial request URL is implicitly the first step if there's history
            if response.history:
                # Add the starting URL for the first redirect
                results['redirect_chain'].append({
                    'status_code': 'START',
                    'url': target_url
                })
                
                # Iterate through history (intermediate steps)
                for resp in response.history:
                    results['redirect_chain'].append({
                        'status_code': resp.status_code,
                        'url': resp.url
                    })

            # The final URL after all redirects
            results['final_url'] = response.url
            final_domain = get_domain(results['final_url'])

            # --- 2. Extract Extensions (Linked URLs) ---
            
            # Parse the content of the final page
            soup = BeautifulSoup(response.text, 'html.parser')
            
            seen_links = set()
            
            for link_tag in soup.find_all('a', href=True):
                href = link_tag.get('href')
                
                # Skip mailto, tel, javascript links
                if href and not href.startswith(('mailto:', 'tel:', 'javascript:', '#')):
                    
                    # Convert relative URL to absolute URL
                    absolute_url = urljoin(results['final_url'], href)
                    
                    # Check if link is new and unique
                    if absolute_url not in seen_links:
                        seen_links.add(absolute_url)
                        
                        link_domain = get_domain(absolute_url)
                        
                        # Determine if the link is internal (same domain) or external
                        is_internal = link_domain == final_domain
                        
                        results['links'].append({
                            'url': absolute_url,
                            'is_internal': is_internal,
                            'type': 'Internal' if is_internal else 'External'
                        })

    except requests.exceptions.RequestException as e:
        # Handle network errors, timeouts, and connection problems
        return {'error': f"Connection Error: Could not reach the URL or connection timed out. Details: {e}"}
    except Exception as e:
        # Catch any other unexpected error
        return {'error': f"An unexpected error occurred during processing. Details: {e}"}

    return results

app = Flask(__name__)

@app.route('/', methods=['GET'])
def index():
    """Renders the main input form."""
    return render_template_string(INDEX_HTML)

@app.route('/discover', methods=['POST'])
def discover():
    """Handles the URL submission and displays results."""
    url_input = request.form.get('url_input', '').strip()

    if not is_valid_url(url_input):
        return render_template_string(INDEX_HTML, error="Please enter a valid URL (e.g., https://example.com).")

    # Run the discovery process
    data = discover_url_data(url_input)

    if 'error' in data:
        return render_template_string(INDEX_HTML, error=data['error'])

    # Generate a unique key to store the data for CSV download
    data_key = os.urandom(16).hex()
    temporary_data_store[data_key] = data
    
    # Render the results page
    return render_template_string(
        INDEX_HTML, 
        results=data, 
        original_url=url_input,
        data_key=data_key
    )

@app.route('/download_csv', methods=['GET'])
def download_csv():
    """Generates and serves the results as a CSV file."""
    data_key = request.args.get('data_key')
    data = temporary_data_store.pop(data_key, None) # Retrieve and remove data

    if not data or 'error' in data:
        return "Data not found or expired.", 404

    # Create an in-memory CSV file
    output = io.StringIO()
    writer = csv.writer(output)

    # 1. Write Redirection Chain Data
    writer.writerow(['--- REDIRECTION CHAIN (Lengthened URLs) ---', '', ''])
    writer.writerow(['Step', 'Status Code', 'URL'])
    
    # Prepare the chain including the final step
    full_chain = data['redirect_chain']
    if not full_chain or full_chain[-1].get('url') != data['final_url']:
        full_chain.append({
            'status_code': 'FINAL',
            'url': data['final_url']
        })

    for i, entry in enumerate(full_chain):
        writer.writerow([i + 1, entry.get('status_code', 'N/A'), entry['url']])
    
    writer.writerow([]) # Blank line for separation

    # 2. Write Extracted Extensions Data
    writer.writerow(['--- EXTRACTED URL EXTENSIONS ---', '', ''])
    writer.writerow(['URL Extension', 'Link Type'])
    
    for link in data['links']:
        writer.writerow([link['url'], link['type']])

    # Move the cursor to the beginning of the stream
    output.seek(0)

    # Return the CSV file for download
    return send_file(
        io.BytesIO(output.getvalue().encode('utf-8')),
        mimetype='text/csv',
        as_attachment=True,
        download_name='url_discovery_data.csv'
    )

if __name__ == '__main__':
    # When running locally, use a safe default port and debug mode
    app.run(debug=True)

# Important Note: In a production environment, temporary_data_store should be replaced
# with a persistent database (like Firestore) or a secure cache.
