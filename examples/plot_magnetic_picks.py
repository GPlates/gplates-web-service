#!/usr/bin/env python3
# use gplately conda env to run
# conda create -n my-env gplately
import json
import os
from pathlib import Path

import cartopy.crs as ccrs
import matplotlib.pyplot as plt
import requests
from matplotlib.colors import LinearSegmentedColormap, Normalize, hsv_to_rgb
from shapely.geometry import shape

# cartopy, matplotlib, requests, shapely are required to run this example
# pip3 install cartopy matplotlib requests shapely

# This example gets the GSFML magnetic anomaly identification picks from the
# "earth/get_magnetic_picks" endpoint and plots them on a global map in
# Mollweide projection. The picks are coloured by their age with the same
# colour palette GPlately uses for its age grids.
# Note that the magnetic picks live in the server's database. The endpoint only
# works on a server whose database has been loaded with
# "python manage.py load_magnetic_picks". See https://gwsdoc.gplates.org/magnetic-picks

SERVER_URL = os.getenv("GWS_SERVER_URL")
if not SERVER_URL:
    SERVER_URL = "https://gws.gplates.org"
    print(f"Using server URL in script {SERVER_URL}")
else:
    print(f"Using server URL in environment variable {SERVER_URL}")

script_path = os.path.dirname(os.path.realpath(__file__))
output_path = f"{script_path}/output/"
Path(output_path).mkdir(parents=True, exist_ok=True)

# A copy of the GMT colour palette table which GPlately uses for its age grids,
# from https://github.com/GPlates/gplately/blob/master/gplately/data/agegrid.cpt
# If you have GPlately installed, "gplately.get_age_grid_cmap()" returns the
# same colormap as the load_gmt_cpt() function below.
CPT_FILE = f"{script_path}/data/agegrid.cpt"

# the ocean region to plot -- "atlantic", "indian", "pacific",
# "marginal_backarc_basins", or "all" for every region
REGION = "all"

# how many picks to ask for in a single request. The endpoint returns at most
# 50000 picks per request, so the whole data set(around 100000 picks) needs a
# few requests. See the "paging" note in the get_picks() function below.
PAGE_SIZE = 10000

# the plate reconstruction model used to draw the present-day coastlines
MODEL = "MERDITH2021"


def load_gmt_cpt(cpt_file):
    """Build a matplotlib colormap from a GMT colour palette table(.cpt) file.

    Returns a (colormap, min_value, max_value) tuple. The two values are the
    ends of the range the colour palette covers, 0 and 200(Ma) for agegrid.cpt.

    This function does the same thing as "gplately.get_age_grid_cmap()". It is
    repeated here so that this example only needs cartopy and matplotlib.
    """
    values = []
    colours = []
    color_model = "RGB"
    with open(cpt_file, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if "COLOR_MODEL" in line and "HSV" in line:
                color_model = "HSV"
            # "#" is a comment. The B(background), F(foreground) and N(nan)
            # lines give the colours of values outside the palette's range.
            if line[0] in ["#", "B", "F", "N"]:
                continue
            columns = line.split()
            if len(columns) >= 8:
                # the old cpt format, e.g. "0  135 42 43  5  135 42 43"
                low, high = columns[0], columns[4]
                low_colour, high_colour = columns[1:4], columns[5:8]
            elif len(columns) >= 4:
                # the new cpt format, e.g. "0  135/42/43  5  135/42/43"
                low, high = columns[0], columns[2]
                low_colour = columns[1].split("/")
                high_colour = columns[3].split("/")
            else:
                continue
            for value, colour in ((low, low_colour), (high, high_colour)):
                values.append(float(value))
                if color_model == "HSV":
                    h, s, v = (float(c) for c in colour)
                    colours.append(list(hsv_to_rgb([h / 360.0, s, v])))
                else:
                    colours.append([float(c) / 255.0 for c in colour])

    if not values:
        raise Exception(f"No colour was found in the cpt file {cpt_file}!")

    # matplotlib wants the stops at positions between 0 and 1
    begin, end = values[0], values[-1]
    stops = [((v - begin) / (end - begin), c) for v, c in zip(values, colours)]
    return LinearSegmentedColormap.from_list("agegrid", stops), begin, end


def get_picks(region):
    """Get all the magnetic picks in a region from the web service.

    Returns (lons, lats, ages) -- three lists of the same length, holding the
    present-day coordinates of the picks and their ages in Ma.

    The endpoint only returns a limited number of picks per request, so this
    function pages through the data set with "start_index" and "end_index".
    The order of the picks is stable across requests, so no pick is skipped or
    returned twice.
    """
    lons = []
    lats = []
    ages = []
    no_age_count = 0
    start_index = 0
    total_matched = None

    while total_matched is None or start_index < total_matched:
        url = (
            f"{SERVER_URL}/earth/get_magnetic_picks/?region={region}"
            f"&start_index={start_index}&end_index={start_index + PAGE_SIZE}"
        )
        r = requests.get(url)
        if r.status_code != 200:
            raise Exception(
                f"Failed to get the magnetic picks! {url}\n{r.status_code} {r.text}"
            )
        data = json.loads(r.text)
        total_matched = data["total_matched"]
        print(
            f"got {data['returned']} picks "
            f"({start_index}-{data['end_index']} of {total_matched})"
        )

        if data["returned"] == 0:
            break  # no more picks

        for feature in data["features"]:
            # "geek2007" is the age of the pick in Ma, on the
            # Gee & Kent (2007) timescale. A few picks have no age.
            age = feature["properties"]["geek2007"]
            if age is None:
                no_age_count += 1
                continue
            lon, lat = feature["geometry"]["coordinates"]
            lons.append(lon)
            lats.append(lat)
            ages.append(age)

        start_index = data["end_index"]

    if no_age_count:
        print(f"{no_age_count} pick(s) have no age and are not plotted.")
    return lons, lats, ages


def plot_magnetic_picks(region, model):
    lons, lats, ages = get_picks(region)
    if not ages:
        raise Exception(f"No magnetic pick with an age was returned for '{region}'!")
    print(f"plotting {len(ages)} picks, aged from {min(ages)} to {max(ages)} Ma")

    fig = plt.figure(figsize=(16, 9))
    ax = plt.axes(projection=ccrs.Mollweide())

    ax.set_global()
    ax.gridlines(linewidth=0.5, color="grey", alpha=0.5)

    # draw the present-day coastlines, so that it is easy to see where the
    # picks are
    r = requests.get(f"{SERVER_URL}/reconstruct/coastlines/?model={model}&time=0")
    if r.status_code != 200:
        raise Exception("Failed to get coastlines!")

    geoms = [shape(feature["geometry"]).buffer(0) for feature in r.json()["features"]]
    ax.add_geometries(
        geoms,
        crs=ccrs.PlateCarree(),
        facecolor="lightgrey",
        edgecolor="grey",
        alpha=0.8,
    )

    # colour the picks by age. The colour palette covers 0 to 200 Ma, so the
    # colour of a pick means the same thing as the colour of a GPlately age
    # grid cell, whatever the age range of the picks being plotted happens
    # to be.
    cmap, min_age, max_age = load_gmt_cpt(CPT_FILE)
    picks = ax.scatter(
        lons,
        lats,
        c=ages,
        s=1.5,
        cmap=cmap,
        norm=Normalize(vmin=min_age, vmax=max_age),
        linewidths=0,
        transform=ccrs.PlateCarree(),
    )

    colorbar = fig.colorbar(
        picks, ax=ax, orientation="horizontal", shrink=0.6, pad=0.05
    )
    colorbar.set_label("Age (Ma)", fontsize=14)

    region_name = "all regions" if region == "all" else region.replace("_", " ")
    plt.title(
        f"GSFML magnetic picks -- {len(ages)} picks in {region_name}", fontsize=20
    )

    output_file = f"{output_path}/magnetic-picks-{region}.png"
    fig.savefig(output_file, dpi=120, bbox_inches="tight")
    plt.close(fig)

    print(f"Done! The magnetic picks image has been saved in {output_file}.")
    return output_file


if __name__ == "__main__":
    plot_magnetic_picks(REGION, MODEL)
