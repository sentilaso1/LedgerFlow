# Spark 3.5.2 (Java 17) with the Kafka source and the Iceberg runtime baked in, so the sink starts without
# resolving packages at runtime. Jar versions are pinned: Iceberg 1.9.2 matches the REST catalog image, and the
# Kafka connector matches the Spark version (its client and pool dependencies are listed explicitly).
FROM apache/spark:3.5.2-java17-python3

ARG MAVEN=https://repo1.maven.org/maven2
ADD --chmod=644 ${MAVEN}/org/apache/iceberg/iceberg-spark-runtime-3.5_2.12/1.9.2/iceberg-spark-runtime-3.5_2.12-1.9.2.jar /opt/spark/jars/
ADD --chmod=644 ${MAVEN}/org/apache/iceberg/iceberg-aws-bundle/1.9.2/iceberg-aws-bundle-1.9.2.jar /opt/spark/jars/
ADD --chmod=644 ${MAVEN}/org/apache/spark/spark-sql-kafka-0-10_2.12/3.5.2/spark-sql-kafka-0-10_2.12-3.5.2.jar /opt/spark/jars/
ADD --chmod=644 ${MAVEN}/org/apache/spark/spark-token-provider-kafka-0-10_2.12/3.5.2/spark-token-provider-kafka-0-10_2.12-3.5.2.jar /opt/spark/jars/
ADD --chmod=644 ${MAVEN}/org/apache/kafka/kafka-clients/3.4.1/kafka-clients-3.4.1.jar /opt/spark/jars/
ADD --chmod=644 ${MAVEN}/org/apache/commons/commons-pool2/2.11.1/commons-pool2-2.11.1.jar /opt/spark/jars/

COPY --chown=spark:spark jobs/ /opt/ledgerflow/jobs/
COPY --chown=spark:spark spark-defaults.conf /opt/spark/conf/spark-defaults.conf

# the named checkpoint volume inherits this ownership on first use
USER root
RUN mkdir -p /checkpoints && chown spark:spark /checkpoints
USER spark
WORKDIR /opt/ledgerflow
ENTRYPOINT ["/opt/spark/bin/spark-submit", "--master", "local[2]", "--driver-memory", "1g"]
CMD ["/opt/ledgerflow/jobs/coinbase_sink.py"]
