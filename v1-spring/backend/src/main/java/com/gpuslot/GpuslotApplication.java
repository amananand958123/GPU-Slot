package com.gpuslot;

import org.springframework.boot.SpringApplication;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.boot.autoconfigure.SpringBootApplication;

@SpringBootApplication
@EnableScheduling
public class GpuslotApplication {

	public static void main(String[] args) {
		SpringApplication.run(GpuslotApplication.class, args);
	}

}
