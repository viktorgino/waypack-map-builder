# The programs that make a Waypack, with fixed versions. The same image is for developers and for the builds on GitHub.
# The script make-image builds it.
#
# All packages of Debian come from the archive of one day, so the image is the same whenever it is built.
ARG PROGRAMS=programs
FROM docker.io/library/debian:trixie-20261218-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979 AS base
RUN rm -f /etc/apt/sources.list.d/* && printf '%s\n' \
    'deb [check-valid-until=no] http://snapshot.debian.org/archive/debian/20261220T000000Z trixie main' \
    'deb [check-valid-until=no] http://snapshot.debian.org/archive/debian-security/20261220T000000Z trixie-security main' \
    > /etc/apt/sources.list \
 && printf '%s\n' 'Acquire::Retries "10";' 'APT::Install-Recommends "false";' > /etc/apt/apt.conf.d/90waypack

# Tilemaker for the tiles. Debian has 3.0.0. The later versions fix faults with relations and areas,
# and nobody publishes packages of 3.2.0 for Debian, so it is built here. It still loses areas and parts of long lines,
# tilemaker.patch says why and corrects it.
FROM base AS tilemaker
RUN apt-get update && apt-get install -y ca-certificates curl g++ cmake make patch liblua5.1-0-dev libsqlite3-dev libshp-dev \
    libboost-program-options-dev libboost-filesystem-dev libboost-system-dev rapidjson-dev
RUN curl -fsSL --retry 8 --retry-all-errors -o /tmp/tilemaker.tar.gz https://github.com/systemed/tilemaker/archive/refs/tags/v3.2.0.tar.gz \
 && echo '7f8a49412e6e0fbe8d9230ccf8ec8a9be442c9d765d4bd6a63465ca82c087f75  /tmp/tilemaker.tar.gz' | sha256sum -c \
 && mkdir /src && tar -xzf /tmp/tilemaker.tar.gz -C /src --strip-components=1
# The checksum has to be changed together with the file. So this file changes as well, and everything that keeps the
# programs because of it, like make-image, makes them again.
COPY tilemaker.patch /tmp/
RUN echo '07221fa63d2fdb399b486b10d4706a0341af4d73b25f2704e190a96ca6823506  /tmp/tilemaker.patch' | sha256sum -c \
 && patch --directory=/src --strip=1 --fuzz=0 < /tmp/tilemaker.patch
# one compiler at a time needs about 2 GB of memory
ARG JOBS=2
RUN cmake -S /src -B /build -DCMAKE_BUILD_TYPE=Release && cmake --build /build --target tilemaker --parallel $JOBS \
 && strip /build/tilemaker

# Valhalla for the routes. Navit reads its tiles with the same version. This is the package that the project publishes,
# building it takes more than an hour and more memory than many computers have.
FROM base AS valhalla
RUN apt-get update && apt-get install -y ca-certificates curl unzip
RUN W=pyvalhalla-3.9.3-cp312-abi3-manylinux_2_28_x86_64.whl \
 && curl -fsSL --retry 8 --retry-all-errors -o /tmp/$W https://files.pythonhosted.org/packages/33/04/1ac26dad7a2933684b03a7569ad519777eeb1742c1942eba76144504d5a8/$W \
 && echo "3b9aea5b8035ca5a5cb3073f8ca36a85402ec6cc6b629e47f3f1e7bc5a4d7873  /tmp/$W" | sha256sum -c \
 && mkdir /opt/valhalla && unzip -q /tmp/$W -d /opt/valhalla && chmod +x /opt/valhalla/valhalla/bin/*

FROM base AS tools
RUN apt-get update && apt-get install -y ca-certificates curl liblua5.1-0 libsqlite3-0 libshp4 libboost-program-options1.83.0 \
    libboost-filesystem1.83.0 osmium-tool python3 python3-kopeninghours python3-numpy python3-pyosmium python3-shapely \
    libsqlite3-mod-spatialite zstd \
 && rm -rf /var/lib/apt/lists/*

FROM tools AS programs
COPY --from=tilemaker /build/tilemaker /usr/local/bin/tilemaker
COPY --from=tilemaker /src/LICENCE.txt /usr/share/doc/tilemaker/copyright
COPY --from=valhalla /opt/valhalla /opt/valhalla

# The files of this repository. make-image says where the finished programs are, otherwise they come from above.
FROM ${PROGRAMS}
COPY . /opt/waypack
# files of the tool and of the caller only, whatever the current folder is
ENV PYTHONSAFEPATH=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/opt/waypack
ENTRYPOINT ["python3", "-m", "waypack.build"]
