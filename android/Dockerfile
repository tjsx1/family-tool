FROM ubuntu:24.04
RUN apt-get update && apt-get install -y --no-install-recommends openjdk-17-jdk-headless aapt zipalign apksigner curl unzip ca-certificates zip && rm -rf /var/lib/apt/lists/*
RUN mkdir /sdk && cd /sdk && curl -fsSLO https://dl.google.com/android/repository/platform-34-ext7_r03.zip && unzip -qj platform-34-ext7_r03.zip '*/android.jar' && rm *.zip \
 && curl -fsSL -o r8.jar https://dl.google.com/dl/android/maven2/com/android/tools/r8/8.13.25/r8-8.13.25.jar
